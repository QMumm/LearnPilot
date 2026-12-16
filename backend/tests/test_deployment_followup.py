"""Public deployment regression checks using isolated account registries."""

from concurrent.futures import ThreadPoolExecutor
import sqlite3
import threading

from fastapi.testclient import TestClient
from fastapi import HTTPException
from pydantic import ValidationError
import pytest

from app import auth
from app.config import Settings, get_settings

PASSWORD = "followup-test-password-2026"


@pytest.fixture
def browser(client, monkeypatch, tmp_path):
    settings = get_settings()
    monkeypatch.setattr(settings, "auth_enabled", True)
    monkeypatch.setattr(settings, "public_origin", "https://testserver")
    monkeypatch.setattr(settings, "auth_cookie_secure", True)
    monkeypatch.setattr(settings, "auth_admin_password", PASSWORD)
    monkeypatch.setattr(auth, "DATA_DIR", tmp_path)
    auth.initialize_auth()
    from app.main import app

    # The outer session fixture owns lifecycle; this client only exercises HTTP.
    result = TestClient(app, base_url="https://testserver", headers={"Origin": "https://testserver"})
    try:
        yield result
    finally:
        result.close()


def _login(browser):
    response = browser.post("/api/auth/login", json={"username": "admin", "password": PASSWORD})
    assert response.status_code == 200, response.text
    return response


@pytest.mark.parametrize("path,payload,secrets", [
    ("/api/auth/login", {"username": "admin", "password": "sensitive-password-" * 10}, ["sensitive-password-"]),
    ("/api/auth/password", {"current_password": "secret-current-" * 12, "new_password": "private"}, ["secret-current-", "private"]),
])
def test_validation_errors_never_echo_credentials(browser, path, payload, secrets):
    _login(browser)
    response = browser.request("PUT" if path.endswith("password") else "POST", path, json=payload)
    assert response.status_code == 422
    assert all(secret not in response.text for secret in secrets)
    assert response.json()["detail"][0]["loc"]


def test_slow_password_verification_does_not_hold_registry_write_lock(browser, monkeypatch):
    _login(browser)
    token = browser.cookies.get(auth.COOKIE_NAME)
    verifying = threading.Event()
    release = threading.Event()
    original = auth.verify_password

    def paused_verify(password, encoded):
        verifying.set()
        assert release.wait(5)
        return original(password, encoded)

    monkeypatch.setattr(auth, "verify_password", paused_verify)
    with ThreadPoolExecutor(max_workers=2) as pool:
        login = pool.submit(auth.login, "admin", PASSWORD, "192.0.2.15")
        assert verifying.wait(3)
        logout = pool.submit(auth.logout, token)
        try:
            logout.result(timeout=0.75)
        finally:
            release.set()
        login.result(timeout=5)
    assert auth.authenticate(token) is None


@pytest.mark.parametrize("database_url", ["sqlite:///:memory:", "sqlite:///../outside-volume.db", "sqlite:////outside/learnpilot.db"])
def test_production_rejects_database_outside_managed_data_directory(database_url):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, app_env="production", auth_enabled=True,
                 auth_cookie_secure=True, public_origin="https://learn.example.com",
                 database_url=database_url, worker_threads=2)


def test_account_control_schema_has_explicit_version_and_rejects_future_version(browser):
    with auth.control_db() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1
        connection.execute("PRAGMA user_version=999")
    with pytest.raises(RuntimeError, match="version"):
        auth.initialize_auth()


def test_stale_tab_identity_cannot_write_settings_after_cookie_changes(browser):
    admin_id = _login(browser).json()["id"]
    created = browser.post("/api/auth/users", json={"username": "other-person", "password": PASSWORD})
    assert created.status_code == 201
    browser.post("/api/auth/logout")
    assert browser.post("/api/auth/login", json={"username": "other-person", "password": PASSWORD}).status_code == 200
    before = browser.get("/api/settings/review").json()
    response = browser.put("/api/settings/review", headers={"X-LearnPilot-User": admin_id},
                           json={"intervals_days": [5, 10, 20], "failure_days": 2})
    assert response.status_code == 401
    assert browser.get("/api/settings/review").json() == before
    assert browser.get("/api/auth/me", headers={"X-LearnPilot-User": created.json()["id"]}).status_code == 200


def test_login_cannot_resurrect_a_concurrently_disabled_account(browser, monkeypatch):
    _login(browser)
    created = browser.post("/api/auth/users", json={"username": "disabled-race", "password": PASSWORD}).json()
    admin_id = browser.get("/api/auth/me").json()["id"]
    original = auth.verify_password

    def disable_during_verification(password, encoded):
        valid = original(password, encoded)
        auth.disable_user(created["id"], admin_id)
        return valid

    monkeypatch.setattr(auth, "verify_password", disable_during_verification)
    with pytest.raises(HTTPException) as error:
        auth.login("disabled-race", PASSWORD, "192.0.2.10")
    assert error.value.status_code == 401
    with auth.control_db() as connection:
        assert connection.execute("SELECT count(*) FROM sessions WHERE user_id=?", (created["id"],)).fetchone()[0] == 0


def test_password_changes_are_rate_limited_before_verification(browser):
    _login(browser)
    for _ in range(5):
        response = browser.put("/api/auth/password", json={"current_password": "incorrect", "new_password": "new-strong-test-password"})
        assert response.status_code == 400
    response = browser.put("/api/auth/password", json={"current_password": "incorrect", "new_password": "new-strong-test-password"})
    assert response.status_code == 429
    assert browser.get("/api/auth/me").status_code == 200


def test_simultaneous_password_change_does_not_overwrite_newer_password(browser, monkeypatch):
    _login(browser)
    user_id = browser.get("/api/auth/me").json()["id"]
    original = auth.password_hash
    concurrent = original("concurrent-password-2026")

    def replacement_hash(password):
        with auth.control_db() as connection:
            connection.execute("UPDATE users SET password_hash=? WHERE id=?", (concurrent, user_id))
        return original(password)

    monkeypatch.setattr(auth, "password_hash", replacement_hash)
    response = browser.put("/api/auth/password", json={"current_password": PASSWORD, "new_password": "replacement-password-2026"})
    assert response.status_code == 409
    with auth.control_db() as connection:
        assert connection.execute("SELECT password_hash FROM users WHERE id=?", (user_id,)).fetchone()[0] == concurrent


def test_unversioned_account_registry_upgrade_preserves_users_sessions_and_passwords(browser):
    _login(browser)
    token = browser.cookies.get(auth.COOKIE_NAME)
    with auth.control_db() as connection:
        before = [tuple(row) for row in connection.execute("SELECT * FROM users")]
        connection.execute("PRAGMA user_version=0")
    auth.initialize_auth()
    assert auth.authenticate(token)
    with auth.control_db() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1
        assert [tuple(row) for row in connection.execute("SELECT * FROM users")] == before


def test_production_accepts_the_managed_database_file():
    from app.config import DATA_DIR

    Settings(_env_file=None, app_env="production", auth_enabled=True,
             auth_cookie_secure=True, public_origin="https://learn.example.com",
             database_url=f"sqlite:///{(DATA_DIR / 'learnpilot.db').as_posix()}", worker_threads=2)


def test_startup_validation_and_settings_repr_hide_environment_credentials():
    admin_secret = "startup-admin-credential-2026"
    model_secret = "startup-model-key-2026"
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None, app_env="production", auth_enabled=False,
                 auth_admin_password=admin_secret, deepseek_api_key=model_secret)
    assert admin_secret not in str(error.value) and model_secret not in str(error.value)
    settings = Settings(_env_file=None, auth_admin_password=admin_secret, deepseek_api_key=model_secret)
    assert admin_secret not in repr(settings) and model_secret not in repr(settings)
    with pytest.raises(ValidationError) as invalid_field:
        Settings(_env_file=None, worker_threads="configuration-private-value")
    assert "configuration-private-value" not in str(invalid_field.value)


def test_temporary_account_registry_failure_does_not_kill_background_worker(browser, monkeypatch):
    from app.services.jobs import JobRunner

    runner = JobRunner(workers=1)
    done = threading.Event()
    errors = []
    calls = 0

    def transient_registry_error():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise sqlite3.OperationalError("temporary account registry lock")
        return ["local"]

    def execute(_entry):
        done.set()
        runner._stop.set()

    def run():
        try:
            runner._loop()
        except Exception as exc:
            errors.append(exc)

    monkeypatch.setattr(auth, "account_namespaces", transient_registry_error)
    monkeypatch.setattr(runner, "_execute", execute)
    runner._queue.put("durably-accepted-job")
    worker = threading.Thread(target=run)
    worker.start()
    try:
        assert done.wait(1), "A registry discovery error killed the worker before queued work was processed"
    finally:
        runner._stop.set()
        worker.join(3)
    assert errors == []
