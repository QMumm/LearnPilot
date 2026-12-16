from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from app.db import db_session
from app.models import Job, utcnow
from app.services.jobs import JobRunner
from app.tenancy import tenant_scope


def drain(runner):
    order = []
    while not runner._queue.empty():
        order.append(runner._queue.get_nowait())
        runner._queue.task_done()
    assert runner._queue.unfinished_tasks == 0
    return order


def test_age_tracks_oldest_remaining_notification_across_lanes(monkeypatch):
    from app.services import job_queue

    clock = 0
    monkeypatch.setattr(job_queue, "monotonic", lambda: clock)
    pending = job_queue.FairJobQueue()
    pending.put("old", kind="ingest")
    clock = 40
    pending.put("old", kind="ingest")
    pending.put("new", kind="grade_attempt")
    clock = 65
    assert pending.snapshot()["oldest_notification_sec"] == 65
    assert pending.get_nowait() == "new"
    assert pending.snapshot()["oldest_notification_sec"] == 65
    assert pending.get_nowait() == "old"
    assert pending.snapshot()["oldest_notification_sec"] == 0


def test_backlog_rotates_tenants_within_lanes_and_reserves_every_fourth_turn():
    runner = JobRunner(workers=2)
    a, b = "a" * 32, "b" * 32
    for namespace in (a, b):
        with tenant_scope(namespace):
            for i in range(3):
                runner.dispatch_staged("ingest", "material", f"m{i}")
            for i in range(4):
                runner.dispatch_staged("grade_attempt", "attempt", f"g{i}")
    assert runner.snapshot()["pending_grades"] == 8
    assert drain(runner) == [
        (a, "g0"), (b, "g0"), (a, "g1"), (a, "m0"),
        (b, "g1"), (a, "g2"), (b, "g2"), (b, "m0"),
        (a, "g3"), (b, "g3"), (a, "m1"), (b, "m1"), (a, "m2"), (b, "m2"),
    ]
    assert runner.snapshot()["pending_grades"] == 0


def test_concurrent_notifications_are_counted_once_per_tenant():
    runner = JobRunner(workers=2)
    def notify(i):
        with tenant_scope(str(i % 4) * 32):
            runner.dispatch_staged("grade_attempt", "attempt", "shared")
    with ThreadPoolExecutor(10) as pool:
        list(pool.map(notify, range(200)))
    assert runner.snapshot()["pending_grades"] == runner.snapshot()["pending_notifications"] == 4
    assert len(set(drain(runner))) == 4


def test_expired_grade_takes_priority_on_rediscovery(client):
    runner = JobRunner(workers=1)
    now = utcnow()
    with db_session() as session:
        ordinary = Job(kind="create_exam", created_at=now - timedelta(minutes=5))
        grade = Job(kind="grade_attempt", status="running", lease_until=now - timedelta(seconds=1))
        session.add_all([ordinary, grade])
    try:
        runner._reap_expired()
        runner._reap_expired()
        order = drain(runner)
        assert order.index(grade.id) < order.index(ordinary.id)
        assert order.count(grade.id) == order.count(ordinary.id) == 1
    finally:
        with db_session() as session:
            for jid in (ordinary.id, grade.id):
                session.delete(session.get(Job, jid))


def test_sweep_can_discover_work_while_another_transaction_holds_the_write_lock(client):
    from concurrent.futures import TimeoutError
    from sqlalchemy import text

    runner = JobRunner(workers=1)
    with db_session() as session:
        job = Job(kind="grade_attempt")
        session.add(job)
    try:
        with ThreadPoolExecutor(1) as pool, db_session() as writer:
            writer.execute(text("BEGIN IMMEDIATE"))
            try:
                pool.submit(runner._reap_expired).result(timeout=3)
            except TimeoutError as exc:
                raise AssertionError("Routine discovery waited on a writer") from exc
            assert job.id in drain(runner)
    finally:
        with db_session() as session:
            session.delete(session.get(Job, job.id))


def test_renewal_between_discovery_and_requeue_keeps_the_live_claim(client, monkeypatch):
    from contextlib import contextmanager
    from app.services import jobs

    runner = JobRunner(workers=1)
    with db_session() as session:
        job = Job(kind="grade_attempt", status="running", lease_until=None, worker_id="original")
        session.add(job)

    @contextmanager
    def renew_after_read():
        with db_session() as session:
            yield session
        with db_session() as session:
            session.get(Job, job.id).lease_until = utcnow() + timedelta(minutes=2)

    monkeypatch.setattr(jobs, "db_session", renew_after_read)
    try:
        runner._reap_expired()
        assert job.id not in drain(runner)
        with db_session() as session:
            current = session.get(Job, job.id)
            assert current.status == "running" and current.worker_id == "original"
    finally:
        with db_session() as session:
            session.delete(session.get(Job, job.id))
