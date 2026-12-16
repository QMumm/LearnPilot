"""A failed or concurrent settings read must never restore revoked credentials."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import threading
from unittest.mock import Mock

import pytest
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import db_session
from app.models import AppSetting
from app.routers import meta
from app.services import settings_service
from app.services.llm import service as llm_service_module


@pytest.fixture
def settings_state(client, monkeypatch):
    with db_session() as session:
        row = session.get(AppSetting, settings_service.LLM_SETTINGS_KEY)
        previous = dict(row.value_json) if row else None
        if row:
            session.delete(row)
    monkeypatch.setattr(get_settings(), "llm_provider", "deepseek")
    monkeypatch.setattr(get_settings(), "deepseek_api_key", "synthetic-environment-secret")
    monkeypatch.setattr(get_settings(), "deepseek_base_url", "https://environment.invalid/v1")
    provider = Mock(side_effect=AssertionError("A settings failure must not construct a model provider"))
    monkeypatch.setattr(meta, "build_provider", provider)
    monkeypatch.setattr(llm_service_module, "build_provider", provider)
    yield provider
    with db_session() as session:
        row = session.get(AppSetting, settings_service.LLM_SETTINGS_KEY)
        if row:
            session.delete(row)
            session.flush()
        if previous is not None:
            session.add(AppSetting(key=settings_service.LLM_SETTINGS_KEY, value_json=previous))


def _store(values):
    with db_session() as session:
        session.add(AppSetting(key=settings_service.LLM_SETTINGS_KEY, value_json=values))


def _read_stored():
    with db_session() as session:
        row = session.get(AppSetting, settings_service.LLM_SETTINGS_KEY)
        return dict(row.value_json) if row else None


@pytest.mark.parametrize("saved", [{"api_key": ""}, {"provider": "mock"},
                                   {"base_url": "https://saved.invalid", "api_key": "synthetic-saved-secret"}])
def test_unavailable_settings_never_create_a_service_from_environment(settings_state, monkeypatch, saved):
    _store(saved)

    def unavailable():
        raise OSError("private-path-and-synthetic-secret")

    monkeypatch.setattr(settings_service, "_read_overrides", unavailable)
    with pytest.raises(RuntimeError, match="模型设置暂时不可用"):
        llm_service_module.LLMService()
    settings_state.assert_not_called()
    assert _read_stored() == saved


@pytest.mark.parametrize("method,path,payload", [
    ("GET", "/api/settings", None),
    ("GET", "/api/health", None),
    ("GET", "/api/stats/overview", None),
    ("POST", "/api/settings/test", {"provider": "mock"}),
    ("PUT", "/api/settings", {"provider": "mock", "model": "new-model"}),
])
def test_http_settings_outage_is_explicit_private_and_preserves_saved_values(client, settings_state, monkeypatch,
                                                                          method, path, payload):
    saved = {"api_key": "", "model": "saved-model"}
    _store(saved)

    def unavailable():
        raise OSError("private-path-and-synthetic-secret")

    monkeypatch.setattr(settings_service, "_read_overrides", unavailable)
    response = client.request(method, path, **({"json": payload} if payload else {}))
    assert response.status_code == 503, response.text
    assert "模型设置暂时不可用" in response.json()["detail"]
    assert "private-path" not in response.text and "synthetic-secret" not in response.text
    assert response.headers["cache-control"] == "no-store"
    assert int(response.headers["retry-after"]) > 0
    settings_state.assert_not_called()
    assert _read_stored() == saved


@pytest.mark.parametrize("existing", [False, True], ids=["first-save", "existing-settings"])
def test_concurrent_partial_save_never_restores_a_cleared_key(settings_state, monkeypatch, existing):
    if existing:
        _store({"api_key": "synthetic-old-secret", "model": "old-model"})
    first_read = threading.Event()
    release_first = threading.Event()
    clear_statement_entered = threading.Event()
    clear_statement_returned = threading.Event()
    clear_finished = threading.Event()
    original_get = Session.get
    original_execute = Session.execute

    def paused_get(session, entity, key, *args, **kwargs):
        row = original_get(session, entity, key, *args, **kwargs)
        if (entity is AppSetting and key == settings_service.LLM_SETTINGS_KEY
                and threading.current_thread().name.startswith("settings-model")):
            first_read.set()
            assert release_first.wait(5)
        return row

    monkeypatch.setattr(Session, "get", paused_get)

    def watch_clear_statement(session, statement, *args, **kwargs):
        is_clear_thread = threading.current_thread().name.startswith("settings-key")
        if is_clear_thread:
            clear_statement_entered.set()
        try:
            return original_execute(session, statement, *args, **kwargs)
        finally:
            if is_clear_thread:
                clear_statement_returned.set()

    monkeypatch.setattr(Session, "execute", watch_clear_statement)

    def clear_key():
        try:
            return settings_service.save_llm_settings({"api_key": ""})
        finally:
            clear_finished.set()

    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="settings-model") as editor:
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="settings-key") as clearer:
            first = editor.submit(settings_service.save_llm_settings, {"model": "new-model"})
            try:
                assert first_read.wait(5)
                second = clearer.submit(clear_key)
                assert clear_statement_entered.wait(5)
                # The clear's database write must wait behind the first
                # transaction, which is paused after acquiring its write lock.
                assert not clear_statement_returned.wait(0.3)
                assert not clear_finished.is_set()
            finally:
                release_first.set()
            first.result(timeout=5)
            second.result(timeout=5)
    assert _read_stored() == {"model": "new-model", "api_key": ""}
    assert settings_service.load_runtime_llm().api_key == ""


@pytest.mark.parametrize("value", [None, [], [["api_key", ""]], "private-synthetic-secret", False,
                                 {"temperature": "private-synthetic-secret"}, {"temperature": float("nan")},
                                 {"temperature": 3}, {"provider": "typo"},
                                 {"base_url": "private-synthetic-secret"}])
def test_corrupt_settings_are_not_treated_as_a_missing_configuration(client, settings_state, value, caplog):
    _store(value)
    response = client.get("/api/settings")
    assert response.status_code == 503, response.text
    assert "private-synthetic-secret" not in response.text
    assert "private-synthetic-secret" not in caplog.text
    settings_state.assert_not_called()


def test_database_failure_is_private_and_recovery_uses_the_original_settings(client, settings_state, monkeypatch, caplog):
    _store({"api_key": "", "provider": "mock"})

    @contextmanager
    def unavailable():
        raise OSError("private-synthetic-secret at private-path")
        yield  # pragma: no cover

    with monkeypatch.context() as patch:
        patch.setattr(settings_service, "db_session", unavailable)
        response = client.get("/api/settings")
        assert response.status_code == 503
        assert "private-synthetic-secret" not in response.text
        assert "private-synthetic-secret" not in caplog.text
    recovered = client.get("/api/settings")
    assert recovered.status_code == 200
    assert recovered.json()["api_key_set"] is False
    assert recovered.json()["provider"] == "mock"
    settings_state.assert_not_called()


def test_commit_failure_preserves_the_saved_key_clear(settings_state, monkeypatch, caplog):
    _store({"api_key": "", "model": "saved-model"})
    original_db = settings_service.db_session

    @contextmanager
    def fail_commit():
        with original_db() as session:
            yield session
            raise OSError("private-synthetic-secret at private-path")

    monkeypatch.setattr(settings_service, "db_session", fail_commit)
    with pytest.raises(RuntimeError, match="模型设置暂时不可用"):
        settings_service.save_llm_settings({"api_key": "synthetic-new-key", "model": "new-model"})
    assert _read_stored() == {"api_key": "", "model": "saved-model"}
    assert "private-synthetic-secret" not in caplog.text


def test_save_returns_its_committed_snapshot_without_a_second_read(settings_state, monkeypatch):
    read = Mock(side_effect=OSError("A follow-up read should not be needed"))
    monkeypatch.setattr(settings_service, "_read_overrides", read)
    runtime = settings_service.save_llm_settings({"api_key": "", "temperature": 0})
    assert runtime.api_key == "" and runtime.offline and runtime.temperature == 0
    assert _read_stored() == {"api_key": "", "temperature": 0}
    read.assert_not_called()


def test_absent_settings_can_still_explicitly_inherit_local_environment(settings_state):
    runtime = settings_service.load_runtime_llm()
    assert runtime.source == "environment"
    assert runtime.api_key == "synthetic-environment-secret"
    assert runtime.base_url == "https://environment.invalid/v1"
    assert runtime.provider == "deepseek"
