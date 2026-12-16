"""History reuse through fresh report sessions, including writes outside the ORM."""

from contextlib import closing
from datetime import datetime, timedelta
import sqlite3

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import Base, _create_engine
from app.models import Answer, Exam, ExamAttempt, KnowledgePoint, Question, Subject, TrainingItem, TrainingSession
from app.services import history_cache as cache, learning_evidence as learning, weekly
from app.tenancy import tenant_scope

NOW = datetime(2026, 12, 15, 8)


def seed(engine, name="队列", at=NOW, count=1):
    Base.metadata.create_all(engine)
    with engine.begin() as db:
        db.execute(Subject.__table__.insert(), dict(id="s", name="考试"))
        db.execute(KnowledgePoint.__table__.insert(), dict(id="k", name=name, subject_id="s"))
        db.execute(Exam.__table__.insert(), dict(id="e", subject_id="s", title="本周"))
        db.execute(ExamAttempt.__table__.insert(), dict(id="a", exam_id="e", status="graded", submitted_at=at))
        db.execute(Question.__table__.insert(), [dict(id=str(i), exam_id="e", kp_ids_json=["k"], ordinal=i,
                                                    stem=f"练习{i}", points=5) for i in range(count)])
        db.execute(Answer.__table__.insert(), [dict(id=str(i), attempt_id="a", question_id=str(i), score=5,
                                                  response_json={"value": "A"}, grading_source="auto") for i in range(count)])


@pytest.fixture
def engine(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "history_cache_mb", 1)
    monkeypatch.setattr(weekly, "utcnow", lambda: NOW)
    monkeypatch.setattr(learning, "utcnow", lambda: NOW)
    db = _create_engine(f"sqlite:///{(tmp_path / 'test.db').as_posix()}", tenant=True)
    try:
        yield db
    finally:
        db.dispose()


def week(engine, page=1, zone="UTC"):
    with Session(engine) as db:
        return weekly.weekly_report(db, "s", 0, zone, pair_page=page)


def topics(engine):
    with Session(engine) as db:
        return learning.retest_topics(db, "s")


def test_cache_reuses_adjacent_pages_but_respects_blocks_and_time_zones(engine):
    seed(engine, at=NOW - learning.DELAY - timedelta(seconds=200), count=201)
    with engine.begin() as db:
        db.execute(TrainingSession.__table__.insert(), [dict(id=str(i), subject_id="s", status="completed",
                   config_json={"retest_answer_id": str(i)}) for i in range(201)])
        db.execute(TrainingItem.__table__.insert(), [dict(session_id=str(i), kp_id="k", answered=True, score=5,
                   answered_at=NOW + timedelta(seconds=i - 200), payload_json={"stem": f"复测{i}", "difficulty": 3})
                   for i in range(201)])
    before = cache.history_cache.snapshot()
    assert len(week(engine).pairs) == len(week(engine, 10).pairs) == 20
    assert len(week(engine, 11).pairs) == 1
    assert week(engine, 12).pairs == []
    assert week(engine, zone="Asia/Shanghai").pair_total == 201
    after = cache.history_cache.snapshot()
    assert after["hits"] - before["hits"] == 2 and after["misses"] - before["misses"] == 3


def test_clock_recalculates_due_without_writes_and_handles_future_answers(engine, monkeypatch):
    seed(engine, at=NOW - learning.DELAY + timedelta(microseconds=1))
    assert not week(engine).due_retests and not topics(engine)[0].due
    before = cache.history_cache.snapshot()
    monkeypatch.setattr(weekly, "utcnow", lambda: NOW + timedelta(microseconds=1))
    monkeypatch.setattr(learning, "utcnow", weekly.utcnow)
    assert week(engine).due_retests == 1 and topics(engine)[0].due
    assert cache.history_cache.snapshot()["hits"] == before["hits"] + 2
    with Session(engine) as db, db.begin():
        db.get(ExamAttempt, "a").submitted_at = NOW + timedelta(hours=1)
    assert week(engine).independent.total == 0
    monkeypatch.setattr(weekly, "utcnow", lambda: NOW + timedelta(hours=1))
    assert week(engine).independent.total == 1
    monkeypatch.setattr(weekly, "utcnow", lambda: NOW)
    assert week(engine).independent.total == 0


def test_local_commit_rollback_and_external_deletion(engine):
    seed(engine)
    assert week(engine).independent.full_marks == 1
    rows = topics(engine)
    rows[0].independent.total = 900
    assert topics(engine)[0].independent.total == 1
    with Session(engine) as db:
        db.get(Answer, "0").score = 0
        db.flush()
        assert weekly.weekly_report(db, "s", 0, "UTC").independent.full_marks == 0
        db.rollback()
    assert week(engine).independent.full_marks == 1
    with Session(engine) as db, db.begin():
        db.get(Answer, "0").grading_source = "manual"
    assert week(engine).manual == topics(engine)[0].manual == 1
    with closing(sqlite3.connect(engine.url.database)) as other:
        other.execute("DELETE FROM answers")
        other.commit()
    assert week(engine).manual == 0 and not topics(engine)


def test_concurrent_commit_keeps_one_report_consistent_and_invalidates_next(engine):
    seed(engine)
    assert week(engine).independent.full_marks == 1
    committed = False

    @event.listens_for(engine, "after_cursor_execute")
    def correct_during_read(conn, cursor, sql, *args):
        nonlocal committed
        if not committed and "FROM subjects" in sql:
            with closing(sqlite3.connect(engine.url.database)) as other:
                other.execute("UPDATE answers SET score = 0")
                other.execute("UPDATE exam_attempts SET grading_status = 'partial'")
                other.commit()
            committed = True

    current = week(engine)
    assert committed and current.independent.full_marks == 1 and current.incomplete_exams == 0
    updated = week(engine)
    assert updated.independent.full_marks == 0 and updated.incomplete_exams == 1


def test_identical_ids_and_versions_are_isolated_by_account_and_connection(engine, tmp_path):
    seed(engine)
    other = _create_engine(f"sqlite:///{(tmp_path / 'other.db').as_posix()}", tenant=True)
    try:
        seed(other, "栈")
        with tenant_scope("a" * 32):
            assert week(engine).covered_names == ["队列"]
            assert topics(engine)[0].kp_name == "队列"
            assert week(other).covered_names == ["栈"] and topics(other)[0].kp_name == "栈"
        before = cache.history_cache.snapshot()["hits"]
        with tenant_scope("b" * 32):
            assert week(engine).covered_names == ["队列"] and topics(engine)[0].kp_name == "队列"
            assert cache.history_cache.snapshot()["hits"] == before
        assert "队列" not in str(cache.history_cache.snapshot())
    finally:
        other.dispose()


def test_disabled_and_unpooled_reads_never_publish_entries(engine, monkeypatch):
    seed(engine)
    unpooled = _create_engine(str(engine.url), pooled=False)
    before = cache.history_cache.snapshot()
    try:
        assert week(unpooled).independent.total == topics(unpooled)[0].independent.total == 1
    finally:
        unpooled.dispose()
    monkeypatch.setattr(get_settings(), "history_cache_mb", 0)
    assert week(engine).independent.total == topics(engine)[0].independent.total == 1
    assert cache.history_cache.snapshot() == before | {"limit_mb": 0}


def test_lru_size_entry_budget_and_expiry(monkeypatch):
    monkeypatch.setattr(get_settings(), "history_cache_mb", 1)
    clock = 0
    monkeypatch.setattr(cache, "monotonic", lambda: clock)
    records = cache.HistoryCache()
    data = b"x" * (512 * 1024)
    records.put((0,), data + b"x", NOW)
    assert records.snapshot()["oversized"] == 1 and records.snapshot()["bytes"] == 0
    records.put((1,), data, NOW)
    records.put((2,), data, NOW)
    assert records.get((1,), NOW) == data
    records.put((3,), data, NOW)
    assert records.get((2,), NOW) is None and records.snapshot()["bytes"] == 1024**2
    for i in range(200):
        records.put((i,), b"x", NOW)
    assert records.snapshot()["entries"] == records.snapshot()["bytes"] == 128
    clock = 300
    assert records.get((199,), NOW) is None
    assert records.snapshot()["entries"] == records.snapshot()["bytes"] == 0
