"""Authenticated process admission, including cancellation and stream lifetime."""

import asyncio
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from app.capacity import Capacity, CapacityMiddleware, JobTimings
from app.config import get_settings
from app.routers import jobs


@pytest.mark.asyncio
async def test_history_slots_release_after_waiter_cancellation_timeout_and_handler_failure(monkeypatch):
    from fastapi import HTTPException

    settings = get_settings()
    monkeypatch.setattr(settings, "history_read_slots", 1)
    monkeypatch.setattr(settings, "history_read_wait_ms", 50)
    capacity = Capacity()

    async def read():
        async with capacity.history_read():
            return True

    async with capacity.history_read():
        waiting = asyncio.create_task(read())
        await asyncio.sleep(0)
        assert capacity.snapshot()["history_reads"]["waiting"] == 1
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        with pytest.raises(HTTPException) as caught:
            await read()
        assert caught.value.status_code == 503 and caught.value.headers["Retry-After"] == "3"
        assert capacity.snapshot()["history_reads"]["active"] == 1
    with pytest.raises(ValueError):
        async with capacity.history_read():
            raise ValueError("interrupted report")
    assert await read()
    assert capacity.snapshot()["history_reads"] == dict(
        limit=1, wait_ms=50, peak=1, active=0, waiting=0, timed_out=1, completed=3, delayed=2,
        recent_timeout=True, oldest_wait_ms=0,
    )
    from app import capacity as module
    later = module.monotonic() + 300
    monkeypatch.setattr(module, "monotonic", lambda: later)
    assert not capacity.snapshot()["history_reads"]["recent_timeout"]


@pytest.mark.asyncio
async def test_history_pressure_preserves_a_separate_bounded_login_lane(monkeypatch):
    from app import capacity as module

    settings = get_settings()
    for field, value in [("max_inflight_expensive", 2), ("max_inflight_login", 1),
                         ("history_read_slots", 1), ("history_read_wait_ms", 5000)]:
        monkeypatch.setattr(settings, field, value)
    now = 0.0
    monkeypatch.setattr(module, "monotonic", lambda: now)
    stats = Capacity()
    assert await stats.enter("expensive") and await stats.enter("expensive")
    assert not await stats.enter("expensive")

    async def query():
        async with stats.history_read():
            return True

    async with stats.history_read():
        task = asyncio.create_task(query())
        await asyncio.sleep(0)
        now = 2.5
        assert await stats.enter("login") and not await stats.enter("login")
        stats.leave("login", 200, .01)
        row = stats.snapshot()["history_reads"]
        assert row["waiting"] == 1 and row["oldest_wait_ms"] == 2500
        assert stats.snapshot()["lanes"]["login"]["completed"] == 1
    assert await task
    assert stats.snapshot()["history_reads"]["oldest_wait_ms"] == 0
    stats.leave("expensive", 200, .01)
    stats.leave("expensive", 200, .01)


def test_operational_warnings_respect_boundaries_and_hide_paths(monkeypatch):
    from app import capacity

    monkeypatch.setattr(get_settings(), "queue_warn_seconds", 60)
    monkeypatch.setattr(get_settings(), "disk_warn_free_mb", 512)
    workers = dict(alive=2, configured=2, stopping=False, oldest_notification_sec=59)
    disk = SimpleNamespace(free=512 * 1024**2)
    monkeypatch.setattr(capacity.shutil, "disk_usage", lambda path: disk)
    assert not capacity.operational_health(workers)["warnings"]
    history = dict(waiting=1, oldest_wait_ms=2499, wait_ms=5000, recent_timeout=False)
    resource = dict(group_bytes=849, group_limit_bytes=1000)
    assert not capacity.operational_health(workers, history=history, resources=resource)["warnings"]
    history.update(oldest_wait_ms=2500, recent_timeout=True)
    resource.update(group_bytes=850)
    assert capacity.operational_health(workers, history=history, resources=resource)["warnings"] == [
        "history_timeout", "history_delayed", "memory_high",
    ]
    disk.free -= 1
    workers.update(alive=1, oldest_notification_sec=60)
    assert capacity.operational_health(workers)["warnings"] == ["workers_unavailable", "queue_delayed", "disk_low"]

    def unavailable(path):
        raise OSError("private path")

    monkeypatch.setattr(capacity.shutil, "disk_usage", unavailable)
    snapshot = capacity.operational_health(workers)
    assert snapshot["disk_free_mb"] is None and "disk_unknown" in snapshot["warnings"]
    assert "private" not in str(snapshot)


def test_account_activity_is_bounded_and_does_not_use_raw_identifiers():
    from app.tenancy import tenant_scope

    timings = JobTimings()
    with tenant_scope("b" * 32):
        timings.record("grade_attempt", 10, 20, failed=True)
    with tenant_scope("a" * 32):
        for _ in range(512):
            timings.record("ingest", .05, .8, failed=False)
    rows = timings.activity.snapshot()
    assert len(rows) == 1 and "a" * 32 not in str(rows)
    assert rows[0]["samples"] == 512 and rows[0]["failed"] == 0
    assert rows[0]["wait_p95_ms"] == 50 and rows[0]["run_p95_ms"] == 800


def test_job_timings_have_bounded_window_and_fixed_names():
    timings = JobTimings()
    assert timings.snapshot()["grade_attempt"]["wait_p95_ms"] is None
    timings.record("private-job-name", 1, 2, failed=True)
    for _ in range(40):
        timings.record("grade_attempt", 100, 100, failed=True)
    for i in range(256):
        timings.record("grade_attempt", i / 1000, (255 - i) / 1000, failed=False)
    stats = timings.snapshot()
    assert "private-job-name" not in stats
    assert stats["grade_attempt"] == {"completed": 296, "failed": 40, "samples": 256,
                                      "wait_p95_ms": 243, "run_p95_ms": 243}


@pytest.mark.parametrize("method,path,lane", [
    ("GET", "/api/stats/overview", "general"),
    ("POST", "/api/auth/login/", "login"),
    ("PATCH", "/api/attempts/a/answers/q", "exam_write"),
    ("POST", "/api/attempts/a/submit", "exam_write"),
    ("POST", "/api/materials/", "upload"),
    ("POST", "/api/materials/paste", "upload"),
    ("GET", "/api/exams/x/pdf", "expensive"),
    ("GET", "/api/training/retests", "expensive"),
    ("GET", "/api/stats/weekly", "expensive"),
    ("POST", "/api/training/sessions/a/items/b/answer", "expensive"),
    ("POST", "/api/attempts/a/answers/q/grade", "expensive"),
    ("GET", "/api/attempts/a/questions/q/sources", "general"),
    ("GET", "/api/jobs/j/events", "stream"),
])
@pytest.mark.asyncio
async def test_inflight_bound_includes_streaming_and_recovers_after_cancel(monkeypatch, method, path, lane):
    monkeypatch.setattr(get_settings(), "auth_enabled", True)
    monkeypatch.setattr(get_settings(), "max_inflight_" + lane, 1)
    monkeypatch.setattr(get_settings(), "exam_write_backlog", 0)
    capacity = Capacity()
    started = asyncio.Event()
    messages = []

    async def send(message):
        messages.append(message)

    async def target(scope, receive, send):
        await send({"type": "http.response.start", "status": 200})
        if scope["path"] == path:
            started.set()
            await asyncio.Future()
        await send({"type": "http.response.body", "body": b"ok"})

    app = CapacityMiddleware(target, capacity)
    scope = {"type": "http", "method": method, "path": path}
    first = asyncio.create_task(app(scope, None, send))
    try:
        await asyncio.wait_for(started.wait(), 2)
        await asyncio.wait_for(app(scope, None, send), 2)
        assert messages[-2]["status"] == 503
        assert dict(messages[-2]["headers"])[b"retry-after"] == b"3"
        assert capacity.snapshot()["lanes"][lane]["rejected"] == 1
        await app(dict(scope, method="GET", path="/api/health/ready"), None, send)
        assert messages[-2]["status"] == 200
        if lane != "exam_write":
            await app(dict(scope, method="POST", path="/api/attempts/a/submit"), None, send)
            assert messages[-2]["status"] == 200
    finally:
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
    assert capacity.snapshot()["lanes"][lane]["active"] == 0
    assert capacity.snapshot()["lanes"][lane]["peak"] == 1


@pytest.mark.asyncio
async def test_history_yields_before_taking_a_slot_and_resumes_after_exam_traffic(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "max_inflight_exam_write", 1)
    monkeypatch.setattr(settings, "history_yield_ms", 1000)
    stats = Capacity()
    assert await stats.enter("exam_write")

    async def query():
        async with stats.history_read():
            return True

    waiting = asyncio.create_task(query())
    await asyncio.sleep(0)
    assert not waiting.done() and stats.snapshot()["history_reads"]["active"] == 0
    assert stats.snapshot()["lanes"]["expensive"]["yielded"] == 1
    stats.leave("exam_write", 200, .2)
    assert await asyncio.wait_for(waiting, .5)
    assert await stats.enter("exam_write")
    monkeypatch.setattr(settings, "history_yield_ms", 20)
    assert await asyncio.wait_for(query(), .5)
    monkeypatch.setattr(settings, "history_yield_ms", 0)
    assert await query()
    assert stats.snapshot()["lanes"]["expensive"]["yielded"] == 2
    stats.leave("exam_write", 200, .2)


@pytest.mark.asyncio
async def test_creation_yields_to_full_exam_lane_and_releases_on_cancel(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "auth_enabled", True)
    monkeypatch.setattr(settings, "max_inflight_exam_write", 1)
    monkeypatch.setattr(settings, "creation_yield_ms", 1000)
    stats = Capacity()
    started = asyncio.Event()

    async def target(*_):
        started.set()

    middleware = CapacityMiddleware(target, stats)
    scope = {"type": "http", "method": "POST", "path": "/api/exams"}
    assert await stats.enter("exam_write")
    task = asyncio.create_task(middleware(scope, None, None))
    await asyncio.sleep(0)
    assert stats.snapshot()["lanes"]["general"]["yielded"] == 1 and not started.is_set()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert stats.snapshot()["lanes"]["general"]["active"] == 0
    monkeypatch.setattr(settings, "creation_yield_ms", 30)
    await asyncio.wait_for(middleware(scope, None, None), timeout=1)
    assert started.is_set()
    monkeypatch.setattr(settings, "creation_yield_ms", 0)
    await middleware(scope, None, None)
    stats.leave("exam_write", 200, .1)
    assert stats.snapshot()["lanes"]["general"]["yielded"] == 2


@pytest.mark.asyncio
async def test_exam_write_fifo_is_bounded_and_cancel_safe(monkeypatch):
    monkeypatch.setattr(get_settings(), "max_inflight_exam_write", 1)
    monkeypatch.setattr(get_settings(), "exam_write_backlog", 2)
    stats = Capacity()
    lane = "exam_write"
    assert await stats.enter(lane)
    first = asyncio.create_task(stats.enter(lane))
    second = asyncio.create_task(stats.enter(lane))
    await asyncio.sleep(0)
    assert not await stats.enter(lane)
    assert stats.snapshot()["lanes"][lane]["waiting"] == 2
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    stats.leave(lane, 200, .1)
    assert await asyncio.wait_for(second, 1)
    monkeypatch.setattr(get_settings(), "exam_write_wait_ms", 50)
    assert not await stats.enter(lane)
    stats.leave(lane, 200, .1)
    row = stats.snapshot()["lanes"][lane]
    assert row["active"] == row["waiting"] == 0
    assert row["rejected"] == 2 and row["peak"] == 1 and row["delayed"] == 3


@pytest.mark.asyncio
async def test_exam_queue_hands_off_cancelled_wakeup_and_multiple_slots(monkeypatch):
    monkeypatch.setattr(get_settings(), "max_inflight_exam_write", 2)
    stats = Capacity()
    lane = "exam_write"
    assert await stats.enter(lane) and await stats.enter(lane)
    waiting = [asyncio.create_task(stats.enter(lane)) for _ in range(4)]
    await asyncio.sleep(0)
    stats.leave(lane, 200, .1)
    stats.leave(lane, 200, .1)
    waiting[0].cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting[0]
    assert await asyncio.wait_for(asyncio.gather(*waiting[1:3]), 1) == [True, True]
    assert not waiting[3].done()
    stats.leave(lane, 200, .1)
    assert await asyncio.wait_for(waiting[3], 1)
    stats.leave(lane, 200, .1)
    stats.leave(lane, 200, .1)
    row = stats.snapshot()["lanes"][lane]
    assert row["peak"] == 2 and row["waiting"] == row["active"] == 0


@pytest.mark.asyncio
async def test_errors_release_and_local_mode_bypasses_limits(monkeypatch):
    async def broken(*_):
        raise ValueError("failure")

    stats = Capacity()
    app = CapacityMiddleware(broken, stats)
    for enabled in (False, True):
        monkeypatch.setattr(get_settings(), "auth_enabled", enabled)
        with pytest.raises(ValueError):
            await app({"type": "http", "method": "GET", "path": "/api/subjects"}, None, None)
        row = stats.snapshot()["lanes"]["general"]
        assert row["active"] == 0 and row["errors_5xx"] == int(enabled)


@pytest.mark.asyncio
async def test_headers_preserve_cookies_cache_and_stream_chunks():
    from app.middleware import SecurityHeadersMiddleware

    messages = []

    async def send(message):
        messages.append(message)

    async def stream(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": [
            (b"set-cookie", b"a=1"), (b"set-cookie", b"b=2"), (b"cache-control", b"no-cache"),
        ]})
        await send({"type": "http.response.body", "body": b"one", "more_body": True})
        assert len(messages) == 2
        await send({"type": "http.response.body", "body": b"two"})

    await SecurityHeadersMiddleware(stream)({"type": "http", "path": "/api/jobs/j/events"}, None, send)
    headers = messages[0]["headers"]
    assert [v for k, v in headers if k == b"set-cookie"] == [b"a=1", b"b=2"]
    assert dict(headers)[b"cache-control"] == b"no-cache"
    assert dict(headers)[b"x-frame-options"] == b"DENY"
    assert [part["body"] for part in messages[1:]] == [b"one", b"two"]


@pytest.mark.asyncio
async def test_idle_sse_reduces_reads_then_resets_on_progress(monkeypatch):
    delays = []
    clock = [0.0]
    snapshots = iter([0, 0, 0, 0, 0, 10, 100])

    async def sleep(delay):
        delays.append(delay)
        clock[0] += delay

    async def receive():
        await asyncio.Future()

    def snapshot(_job):
        value = next(snapshots)
        return {"status": "succeeded" if value == 100 else "running", "progress": value}

    monkeypatch.setattr(jobs, "asyncio", SimpleNamespace(sleep=sleep, to_thread=asyncio.to_thread))
    monkeypatch.setattr(jobs, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(jobs.jobs, "job_snapshot", snapshot)
    request = Request({"type": "http", "method": "GET", "headers": []}, receive)
    response = await jobs.stream_job("task", request)
    events = [event async for event in response.body_iterator]
    assert delays == [0.4, 0.8, 1.6, 2.0, 2.0, 0.4]
    assert len(events) == 4 and "event: done" in events[-1]
