"""Public HTTP requests must stop before consuming unbounded resources."""

import asyncio
import hashlib
import json
import socket
import threading
import time
from uuid import uuid4

from fastapi import Request
from fastapi.testclient import TestClient
import pytest
import httpx
import uvicorn

from app import auth
from app.config import get_settings
from app.routers import jobs

PASSWORD = "http-safety-test-password-2026"


@pytest.fixture
def browser(client, monkeypatch, tmp_path):
    settings = get_settings()
    monkeypatch.setattr(settings, "auth_enabled", True)
    monkeypatch.setattr(settings, "public_origin", "https://testserver")
    monkeypatch.setattr(settings, "auth_admin_password", PASSWORD)
    monkeypatch.setattr(auth, "DATA_DIR", tmp_path)
    auth.initialize_auth()
    from app.main import app

    # The session-scoped client owns the application lifecycle.
    result = TestClient(app, base_url="https://testserver", headers={"Origin": "https://testserver"})
    try:
        yield result
    finally:
        result.close()


def _login(browser):
    response = browser.post("/api/auth/login", json={"username": "admin", "password": PASSWORD})
    assert response.status_code == 200, response.text
    return response.json()


def test_oversized_login_is_rejected_before_json_validation(browser):
    response = browser.post("/api/auth/login", json={"username": "admin", "password": "x" * (17 * 1024)})
    assert response.status_code == 413
    assert "x" * 50 not in response.text
    with auth.control_db() as connection:
        assert connection.execute("SELECT count(*) FROM login_limits").fetchone()[0] == 0


@pytest.mark.parametrize("chunked", [False, True])
def test_oversized_json_cannot_write_learning_data(browser, chunked):
    _login(browser)
    before = browser.get("/api/subjects").json()
    payload = json.dumps({"name": "oversized request", "description": "x" * (2 * 1024 * 1024)}).encode()
    content = iter([payload[:1024], payload[1024:]]) if chunked else payload
    response = browser.post("/api/subjects", content=content, headers={"Content-Type": "application/json"})
    assert response.status_code == 413, response.text[:200]
    assert browser.get("/api/subjects").json() == before


def test_large_paste_keeps_its_document_upload_budget(browser, monkeypatch):
    _login(browser)
    # An ordinary account has its own empty quota; this request-size test must
    # not depend on unfinished synthetic jobs in the session-wide admin DB.
    username = "paste-budget-" + uuid4().hex[:12]
    created = browser.post("/api/auth/users", json={"username": username, "password": PASSWORD})
    assert created.status_code == 201, created.text
    assert browser.post("/api/auth/logout").status_code == 204
    assert browser.post("/api/auth/login", json={"username": username, "password": PASSWORD}).status_code == 200
    subject = browser.get("/api/subjects").json()[0]["id"]
    # Exercise parsing/storage with >2MiB text, without running expensive ingest.
    monkeypatch.setattr(jobs.jobs.runner, "dispatch_staged", lambda *_args: None)
    response = browser.post("/api/materials/paste", json={
        "subject_id": subject, "title": "large allowed paste", "text": "x" * (2 * 1024 * 1024 + 1),
    })
    assert response.status_code == 201, response.text[:200]
    assert browser.delete("/api/materials/" + response.json()["id"]).status_code == 204


def test_chunked_multipart_overflow_closes_spooled_files_and_stops_reading(browser, monkeypatch):
    from app.main import app
    import starlette.formparsers as forms

    _login(browser)
    subject = browser.get("/api/subjects").json()[0]["id"]
    before = browser.get("/api/materials").json()
    monkeypatch.setattr(get_settings(), "request_upload_max_mb", 1)
    created = []
    original = forms.SpooledTemporaryFile

    def spool(*args, **kwargs):
        file = original(*args, **kwargs)
        created.append(file)
        return file

    monkeypatch.setattr(forms, "SpooledTemporaryFile", spool)
    prefix = (f'--budget\r\nContent-Disposition: form-data; name="subject_id"\r\n\r\n{subject}\r\n'
              '--budget\r\nContent-Disposition: form-data; name="files"; filename="large.txt"\r\n'
              'Content-Type: text/plain\r\n\r\n').encode()
    chunks = [prefix + b"x" * 1024, b"y" * (1024 * 1024), b"\r\n--budget--\r\n"]
    consumed = []
    sent = []

    async def run():
        async def receive():
            index = len(consumed)
            if index == len(chunks):
                await asyncio.Future()
            consumed.append(index)
            return {"type": "http.request", "body": chunks[index], "more_body": index + 1 < len(chunks)}

        async def send(message):
            sent.append(message)

        # Deliberately understated length: protection must count actual bytes.
        scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
                 "method": "POST", "scheme": "https", "path": "/api/materials", "query_string": b"",
                 "root_path": "", "http_version": "1.1", "server": ("testserver", 443),
                 "client": ("192.0.2.1", 1234), "headers": [
                     (b"host", b"testserver"), (b"origin", b"https://testserver"),
                     (b"content-type", b"multipart/form-data; boundary=budget"), (b"content-length", b"1"),
                     (b"cookie", f'{auth.COOKIE_NAME}={browser.cookies.get(auth.COOKIE_NAME)}'.encode()),
                 ]}
        await asyncio.wait_for(app(scope, receive, send), 5)

    asyncio.run(run())
    assert next(message["status"] for message in sent if message["type"] == "http.response.start") == 413
    assert consumed == [0, 1], "The rejected request must not drain the remainder"
    assert created and all(file.closed for file in created)
    assert browser.get("/api/materials").json() == before


@pytest.mark.parametrize("revocation", ["logout", "expiry", "disable", "password"])
def test_open_progress_stream_stops_after_session_revocation(browser, monkeypatch, revocation):
    user = _login(browser)
    token = browser.cookies.get(auth.COOKIE_NAME)
    reads = []

    def snapshot(job_id):
        reads.append(job_id)
        return {"id": job_id, "status": "running", "message": str(len(reads))}

    monkeypatch.setattr(jobs.jobs, "job_snapshot", snapshot)

    async def run():
        async def receive():
            await asyncio.Future()

        request = Request({"type": "http", "method": "GET", "path": "/api/jobs/private/events",
                           "headers": [(b"cookie", f"{auth.COOKIE_NAME}={token}".encode())],
                           "state": {"user": auth.authenticate(token)}}, receive)
        response = await jobs.stream_job("private", request)
        source = response.body_iterator
        try:
            assert "event: job" in await anext(source)
            if revocation == "logout":
                auth.logout(token)
            elif revocation == "password":
                auth.change_password(user["id"], PASSWORD, PASSWORD + "new")
            else:
                with auth.control_db() as connection:
                    if revocation == "expiry":
                        connection.execute("UPDATE sessions SET expires_at=0 WHERE token_hash=?",
                                           (hashlib.sha256(token.encode()).hexdigest(),))
                    else:
                        connection.execute("UPDATE users SET is_active=0 WHERE id=?", (user["id"],))
            next_event = await asyncio.wait_for(anext(source), 2)
            assert "event: error" in next_event and "event: job" not in next_event
            assert reads == ["private"], "Revoked sessions must not read another private snapshot"
            with pytest.raises(StopAsyncIteration):
                await anext(source)
        finally:
            await source.aclose()

    asyncio.run(run())


def test_stream_does_not_emit_snapshot_fetched_during_logout(browser, monkeypatch):
    _login(browser)
    token = browser.cookies.get(auth.COOKIE_NAME)
    user = auth.authenticate(token)

    def snapshot(_job_id):
        auth.logout(token)
        return {"id": "private", "status": "running", "message": "must not be sent"}

    monkeypatch.setattr(jobs.jobs, "job_snapshot", snapshot)

    async def run():
        async def receive():
            await asyncio.Future()

        request = Request({"type": "http", "method": "GET", "path": "/api/jobs/private/events",
                           "headers": [(b"cookie", f"{auth.COOKIE_NAME}={token}".encode())],
                           "state": {"user": user}}, receive)
        response = await jobs.stream_job("private", request)
        try:
            event = await anext(response.body_iterator)
            assert "event: error" in event and "must not be sent" not in event
        finally:
            await response.body_iterator.aclose()

    asyncio.run(run())


@pytest.mark.parametrize("http_protocol", ["httptools", "h11"])
def test_real_http_progress_connection_closes_after_logout(browser, monkeypatch, http_protocol):
    """Exercise an open TCP response, concurrent HTTP logout, and stream EOF."""
    from app.main import app
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    import deploy_smoke
    from deploy_smoke import Client as SmokeClient

    original_request = deploy_smoke.Request

    def paced_request(url, data=None, **kwargs):
        if data is not None and not isinstance(data, bytes):
            chunks = data

            def paced():
                # Keep a request tail in flight when the 16KiB body budget
                # rejects it. The client must still obtain the actual 413.
                for chunk in chunks:
                    time.sleep(0.002)
                    yield chunk

            data = paced()
        return original_request(url, data=data, **kwargs)

    monkeypatch.setattr(deploy_smoke, "Request", paced_request)

    _user, token = auth.login("admin", PASSWORD, "192.0.2.15")
    def snapshot(_job_id):
        return {"id": "private", "status": "running", "message": "unchanged"}

    monkeypatch.setattr(jobs.jobs, "job_snapshot", snapshot)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    base_url = f"http://127.0.0.1:{listener.getsockname()[1]}"
    # The outer fixture owns lifecycle; this native server tests HTTP framing.
    server = uvicorn.Server(uvicorn.Config(app, lifespan="off", http=http_protocol,
                                          log_level="error", access_log=False))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not server.started:
            assert thread.is_alive() and time.monotonic() < deadline
            time.sleep(0.01)
        smoke = SmokeClient(base_url)
        for chunked in (False, True):
            smoke.request("/api/auth/login", method="POST", expected=413, chunked=chunked,
                          origin="https://testserver", payload={"username": "budget-check", "password": "x" * (17 * 1024)})
        with httpx.Client(base_url=base_url, timeout=3, trust_env=False,
                          headers={"Cookie": f"{auth.COOKIE_NAME}={token}", "Origin": "https://testserver"}) as client:
            with client.stream("GET", "/api/jobs/private/events") as response:
                assert response.status_code == 200
                lines = response.iter_lines()
                assert next(lines) == "event: job"
                assert "unchanged" in next(lines)
                assert next(lines) == ""
                assert client.post("/api/auth/logout").status_code == 204
                assert next(lines) == "event: error"
                assert "登录已失效" in next(lines)
                assert next(lines) == ""
                assert list(lines) == []
    finally:
        server.should_exit = True
        thread.join(5)
        listener.close()
        assert not thread.is_alive(), "Native HTTP test server did not stop"
