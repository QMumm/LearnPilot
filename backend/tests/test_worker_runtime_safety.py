"""Worker degradation must not create synchronous work or orphan heartbeats."""

from contextlib import contextmanager
from datetime import timedelta
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import delete

from app import auth
from app.config import get_settings
from app.db import db_session
from app.models import Job, Material, utcnow
from app.services import jobs
from app.tenancy import tenant_scope


@pytest.fixture
def queued_job(client):
    with db_session() as session:
        job = Job(kind="test_runtime", ref_id="runtime-isolated", status="queued")
        session.add(job)
        session.flush()
        job_id = job.id
    try:
        yield job_id
    finally:
        with db_session() as session:
            session.execute(delete(Job).where(Job.id == job_id))


@pytest.mark.parametrize("result", ["success", "failed", "lost"])
def test_job_timings_only_observe_committed_owned_results(queued_job, monkeypatch, result):
    runner = jobs.JobRunner(workers=0)
    with db_session() as session:
        job = session.get(Job, queued_job)
        job.kind = "grade_attempt"
        job.created_at = utcnow() - timedelta(seconds=2)

    def handler(*_args):
        if result == "failed":
            raise ValueError("private test payload")
        if result == "lost":
            raise jobs.JobLeaseLost("expired")

    monkeypatch.setattr(jobs, "_handler_for", lambda _kind: handler)
    runner.dispatch(queued_job)
    runner.dispatch(queued_job)
    stats = runner.snapshot()["jobs"]["grade_attempt"]
    assert stats["completed"] == stats["samples"] == int(result != "lost")
    assert stats["failed"] == int(result == "failed")
    if result != "lost":
        assert stats["wait_p95_ms"] >= 2000 and stats["run_p95_ms"] >= 0
    assert "private" not in str(stats) and queued_job not in str(stats)


def test_missing_worker_pool_never_runs_long_job_inside_request(queued_job, monkeypatch):
    runner = jobs.JobRunner(workers=2)
    called = []
    monkeypatch.setattr(jobs, "_handler_for", lambda _kind: lambda *_args: called.append(1))
    runner.dispatch(queued_job)
    assert called == [], "Unavailable background workers must not fall back to HTTP-thread execution"
    with db_session() as session:
        assert session.get(Job, queued_job).status == "queued"
    assert list(runner._queue.queue) == [queued_job]


def test_stopped_runner_preserves_queued_work_instead_of_executing_it(queued_job, monkeypatch):
    runner = jobs.JobRunner(workers=0)
    runner.stop()
    called = []
    monkeypatch.setattr(jobs, "_handler_for", lambda _kind: lambda *_args: called.append(1))
    runner.dispatch(queued_job)
    assert called == []
    with db_session() as session:
        assert session.get(Job, queued_job).status == "queued"


def test_failure_recording_exception_always_stops_heartbeat(queued_job, monkeypatch):
    runner = jobs.JobRunner(workers=0)
    original = jobs.db_session
    calls = 0
    owner = threading.get_ident()

    @contextmanager
    def fail_recording_once():
        nonlocal calls
        if threading.get_ident() == owner:
            calls += 1
            if calls == 2:
                raise sqlite3.OperationalError("temporary failure while saving task error")
        with original() as session:
            yield session

    def fail_handler(*_args):
        raise ValueError("synthetic handler failure")

    monkeypatch.setattr(jobs, "_handler_for", lambda _kind: fail_handler)
    monkeypatch.setattr(jobs, "db_session", fail_recording_once)
    heartbeat_name = "learnpilot-heartbeat-" + queued_job[:8]
    try:
        with pytest.raises(sqlite3.OperationalError):
            runner._execute(queued_job)
        assert not any(thread.name == heartbeat_name and thread.is_alive() for thread in threading.enumerate()), \
            "A failed finalization left a heartbeat renewing the task forever"
        with db_session() as session:
            session.get(Job, queued_job).lease_until = utcnow() - timedelta(seconds=1)
        runner._reap_expired()
        with db_session() as session:
            assert session.get(Job, queued_job).status == "queued"
    finally:
        # On the original implementation, revoke the leaked claim so its
        # heartbeat exits at the next pulse; never leak a test thread.
        with db_session() as session:
            session.get(Job, queued_job).worker_id = "revoked-for-test-cleanup"
        for thread in threading.enumerate():
            if thread.name == heartbeat_name:
                thread.join(16)
                assert not thread.is_alive()


def test_stop_failure_preserves_thread_tracking_until_old_worker_exits(client, monkeypatch):
    runner = jobs.JobRunner(workers=1)
    entered = threading.Event()
    release = threading.Event()
    monkeypatch.setattr(get_settings(), "worker_threads", 1)
    monkeypatch.setattr(runner, "_recover", lambda: None)
    monkeypatch.setattr(runner, "_reap_expired", lambda: None)

    def blocking_handler(_entry):
        entered.set()
        assert release.wait(8)

    monkeypatch.setattr(runner, "_execute", blocking_handler)
    runner._queue.put("slow-synthetic-task")
    runner.start()
    assert entered.wait(3)
    old_thread = runner._threads[0]
    try:
        runner.stop()
        assert old_thread in runner._threads, "Stop forgot a still-running worker"
        runner.start()
        assert runner._stop.is_set(), "Restart cleared the stop signal while an old worker was still alive"
        assert runner._threads == [old_thread]
    finally:
        release.set()
        old_thread.join(3)
        runner.stop()


def test_stop_registry_error_does_not_abort_shutdown_or_lose_thread_tracking(client, monkeypatch):
    runner = jobs.JobRunner(workers=1)

    def unavailable():
        raise sqlite3.OperationalError("registry unavailable on shutdown")

    monkeypatch.setattr(auth, "account_namespaces", unavailable)
    runner.stop()  # Best-effort release must not fail the application shutdown.
    assert runner._stop.is_set()


@pytest.mark.parametrize("stopping", [False, True])
def test_readiness_reports_partial_or_stopping_worker_pool_as_unavailable(client, monkeypatch, stopping):
    alive = threading.Event()
    thread = threading.Thread(target=lambda: alive.wait(3))
    dead = threading.Thread(target=lambda: None)
    dead.start()
    dead.join()
    thread.start()
    monkeypatch.setattr(get_settings(), "worker_threads", 2)
    monkeypatch.setattr(jobs.runner, "_workers", 2)
    monkeypatch.setattr(jobs.runner, "_threads", [thread, dead])
    if stopping:
        # Both consumers can still be alive while shutdown is underway.
        monkeypatch.setattr(jobs.runner, "_workers", 1)
        stopped = threading.Event()
        stopped.set()
        monkeypatch.setattr(jobs.runner, "_stop", stopped)
    try:
        response = client.get("/api/health/ready")
        assert response.status_code == 503
        assert response.json() == {"status": "unavailable"}
    finally:
        alive.set()
        thread.join(3)


def test_zero_worker_mode_remains_synchronous(queued_job, monkeypatch):
    runner = jobs.JobRunner(workers=0)
    called = []
    monkeypatch.setattr(jobs, "_handler_for", lambda _kind: lambda *_args: called.append(1))
    runner.dispatch(queued_job)
    assert called == [1]
    with db_session() as session:
        assert session.get(Job, queued_job).status == "succeeded"


def test_repeated_retry_of_same_active_task_has_one_queue_entry(client, subject_id, monkeypatch):
    runner = jobs.JobRunner(workers=1)
    with db_session() as session:
        material = Material(subject_id=subject_id, title="retry queue budget", status="failed")
        session.add(material)
        session.flush()
        failed = Job(kind="ingest", ref_id=material.id, status="failed")
        session.add(failed)
        session.flush()
        material_id, failed_id = material.id, failed.id
    # Pretend the configured consumer is occupied by a slow model. Every HTTP
    # retry still goes through the real DB-backed retry path.
    monkeypatch.setattr(jobs, "runner", runner)
    occupied = threading.Event()
    thread = threading.Thread(target=lambda: occupied.wait(8))
    thread.start()
    runner._threads.append(thread)
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(lambda _: client.post(f"/api/jobs/{failed_id}/retry"), range(16)))
        assert all(response.status_code == 200 for response in responses)
        ids = {response.json()["id"] for response in responses}
        assert len(ids) == 1
        assert list(runner._queue.queue) == [ids.pop()], "Repeated retries grow the in-memory queue despite task quotas"
    finally:
        occupied.set()
        thread.join(3)
        with db_session() as session:
            session.execute(delete(Job).where(Job.ref_id == material_id))
            session.delete(session.get(Material, material_id))


def test_late_dispatch_cannot_start_after_concurrent_shutdown(queued_job, monkeypatch):
    """A consumer can exit between its while check and the queue read."""
    runner = jobs.JobRunner(workers=1)
    original = runner._queue.get
    fetched = threading.Event()
    resume = threading.Event()
    calls = []
    monkeypatch.setattr(runner, "_reap_expired", lambda: None)

    def pause_get(*args, **kwargs):
        item = original(*args, **kwargs)
        fetched.set()
        assert resume.wait(4)
        return item

    monkeypatch.setattr(runner._queue, "get", pause_get)
    monkeypatch.setattr(runner, "_execute", lambda _entry: calls.append(1))
    runner._queue.put(queued_job)
    thread = threading.Thread(target=runner._loop)
    thread.start()
    assert fetched.wait(2)
    runner._stop.set()
    resume.set()
    thread.join(3)
    assert not thread.is_alive()
    assert calls == [], "A shutdown worker started an unclaimed task"
    assert runner._queue.unfinished_tasks == 0
    with db_session() as session:
        assert session.get(Job, queued_job).status == "queued"


def test_notification_dedup_keeps_different_accounts_separate(queued_job):
    runner = jobs.JobRunner(workers=1)
    for namespace in ("local", "a" * 32, "b" * 32):
        with tenant_scope(namespace):
            runner.dispatch(queued_job)
            runner.dispatch(queued_job)
    assert list(runner._queue.queue) == [queued_job, ("a" * 32, queued_job), ("b" * 32, queued_job)]


def test_clean_stop_allows_restart_without_losing_durable_work(queued_job, monkeypatch):
    runner = jobs.JobRunner(workers=1)
    completed = threading.Event()
    monkeypatch.setattr(get_settings(), "worker_threads", 1)
    monkeypatch.setattr(auth, "account_namespaces", lambda: ["local"])
    monkeypatch.setattr(runner, "_reconcile_resources", lambda: None)
    def handle(ref_id, *_args):
        if ref_id == "runtime-isolated":
            completed.set()

    monkeypatch.setattr(jobs, "_handler_for", lambda _kind: handle)
    # Restart must discover a task accepted after stop, without relying on a
    # previous in-memory wake-up or executing it in the request thread.
    runner.stop()
    runner.dispatch(queued_job)
    assert not completed.is_set()
    runner.start()
    try:
        assert completed.wait(3)
        assert runner.healthy
    finally:
        runner.stop()
    assert not runner.running
    with db_session() as session:
        assert session.get(Job, queued_job).status == "succeeded"


@pytest.mark.parametrize("pause_at", ["before_claim", "after_commit", "handler_lookup"])
def test_shutdown_during_database_claim_never_starts_new_handler(queued_job, monkeypatch, pause_at):
    """A DB wait can outlive stop() after the pre-claim stop check passed."""
    runner = jobs.JobRunner(workers=0)
    entered = threading.Event()
    release = threading.Event()
    original = jobs.db_session
    called = []
    failures = []
    paused = False
    worker_id = None

    @contextmanager
    def pause_claim():
        nonlocal paused
        if pause_at == "before_claim" and threading.get_ident() == worker_id and not paused:
            paused = True
            entered.set()
            assert release.wait(5)
        with original() as session:
            yield session
        if pause_at == "after_commit" and threading.get_ident() == worker_id and not paused:
            paused = True
            entered.set()
            assert release.wait(5)

    def handler_for(_kind):
        if pause_at == "handler_lookup":
            entered.set()
            assert release.wait(5)
        return lambda *_args: called.append(1)

    def execute():
        nonlocal worker_id
        worker_id = threading.get_ident()
        try:
            runner._execute(queued_job)
        except BaseException as error:
            failures.append(error)

    monkeypatch.setattr(jobs, "db_session", pause_claim)
    monkeypatch.setattr(jobs, "_handler_for", handler_for)
    worker = threading.Thread(target=execute)
    worker.start()
    try:
        assert entered.wait(3)
        # Cover shutdown before claim, after its commit, and during lookup.
        runner.stop()
        assert runner._stop.is_set()
    finally:
        release.set()
        worker.join(5)
    assert not worker.is_alive() and not failures
    assert called == [], "A delayed DB claim started new work after shutdown completed"
    with db_session() as session:
        row = session.get(Job, queued_job)
        assert row.status == "queued" and row.worker_id == ""
