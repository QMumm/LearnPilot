"""Training answers commit once and never hold database locks during AI calls."""

import threading
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import event, select

from app.db import db_session, get_engine
from app.models import (
    AiCall,
    Exam,
    ExamAttempt,
    KnowledgePoint,
    Mastery,
    Subject,
    TrainingItem,
    TrainingSession,
)
from app.schemas import TrainingCreate
from app.services import training
from app.services.llm.base import LLMError
from app.services.llm.contracts import TrainingSummary


@pytest.fixture
def training_item(subject_id):
    with db_session() as session:
        kp = KnowledgePoint(subject_id=subject_id, name="训练提交安全性")
        session.add(kp)
        session.flush()
        mastery = Mastery(subject_id=subject_id, kp_id=kp.id, attempts=5, correct=5, score=100, trend_json=[])
        train = TrainingSession(subject_id=subject_id, status="active", target_kp_ids_json=[kp.id])
        session.add_all([mastery, train])
        session.flush()
        item = TrainingItem(session_id=train.id, ordinal=1, type="short", stage="variant", kp_id=kp.id,
                            payload_json={"stem": "请解释栈的特点。", "points": 5,
                                          "answer": {"model_answer": "栈遵循后进先出", "key_points": ["后进先出"]}})
        session.add(item)
        session.flush()
        ids = (train.id, item.id, kp.id)
    yield ids
    with db_session() as session:
        session.delete(session.get(TrainingSession, ids[0]))
        session.delete(session.scalar(select(Mastery).where(Mastery.kp_id == ids[2])))
        session.delete(session.get(KnowledgePoint, ids[2]))


def _summary(**kwargs):
    return TrainingSummary(verdict="达标", mastered=["后进先出"], next_steps=[], encouragement="继续练习")


def _grade(**kwargs):
    return {"comment": "正确"}, 5, "ai"


@pytest.fixture
def short_sqlite_busy_timeout():
    engine = get_engine()
    timeout_key = "training-test-busy-timeout"

    def shorten(connection, record, _proxy):
        record.info[timeout_key] = connection.execute("PRAGMA busy_timeout").fetchone()[0]
        connection.execute("PRAGMA busy_timeout=50")

    def restore(connection, record):
        original = record.info.pop(timeout_key, None)
        if connection is not None and original is not None:
            connection.execute(f"PRAGMA busy_timeout={int(original)}")

    event.listen(engine, "checkout", shorten)
    event.listen(engine, "checkin", restore)
    try:
        yield
    finally:
        event.remove(engine, "checkout", shorten)
        event.remove(engine, "checkin", restore)


@pytest.mark.parametrize("status", ["in_progress", "submitted", "grading", "grading_failed"])
def test_training_rejects_unfinished_source_attempt(subject_id, status):
    with db_session() as session:
        exam = Exam(subject_id=subject_id, title=f"未完成训练来源-{uuid.uuid4().hex}", status="ready")
        session.add(exam)
        session.flush()
        attempt = ExamAttempt(exam_id=exam.id, status=status)
        session.add(attempt)
        session.flush()
        attempt_id = attempt.id
    try:
        with pytest.raises(ValueError, match="来源作答记录"):
            training.create_training(
                TrainingCreate(subject_id=subject_id, source_attempt_id=attempt_id)
            )
        with db_session() as session:
            assert session.scalar(
                select(TrainingSession.id).where(TrainingSession.source_attempt_id == attempt_id)
            ) is None
    finally:
        with db_session() as session:
            session.delete(session.get(Exam, exam.id))


def test_training_rejects_source_attempt_from_another_subject(subject_id):
    with db_session() as session:
        other = Subject(name=f"其他空间-{uuid.uuid4().hex}")
        session.add(other)
        session.flush()
        exam = Exam(subject_id=other.id, title="其他空间试卷", status="ready")
        session.add(exam)
        session.flush()
        attempt = ExamAttempt(exam_id=exam.id, status="graded")
        session.add(attempt)
        session.flush()
        other_id, exam_id, attempt_id = other.id, exam.id, attempt.id
    try:
        with pytest.raises(ValueError, match="来源作答记录"):
            training.create_training(
                TrainingCreate(subject_id=subject_id, source_attempt_id=attempt_id)
            )
        with db_session() as session:
            assert session.scalar(
                select(TrainingSession.id).where(TrainingSession.source_attempt_id == attempt_id)
            ) is None
    finally:
        with db_session() as session:
            session.delete(session.get(Exam, exam_id))
            session.delete(session.get(Subject, other_id))


def test_summary_can_write_audit_log_without_waiting_on_its_own_transaction(
    training_item, monkeypatch, short_sqlite_busy_timeout,
):
    train_id, item_id, _ = training_item

    def summary_with_real_audit_write(**kwargs):
        with db_session() as session:
            session.add(AiCall(provider="mock", model="mock", purpose="summary-lock-test", ok=True))
            session.flush()
        return _summary()

    monkeypatch.setattr(training, "grade_subjective_payload", _grade)
    monkeypatch.setattr(training, "llm_service", lambda: SimpleNamespace(generate=summary_with_real_audit_write))
    result = training.answer_item(train_id, item_id, {"text": "后进先出"})
    assert result["status"] == "completed"
    with db_session() as session:
        assert session.get(TrainingSession, train_id).summary_json["verdict"] == "达标"


def test_concurrent_repeated_answer_counts_mastery_only_once(training_item, monkeypatch):
    train_id, item_id, kp_id = training_item
    second_started = threading.Event()
    first_finished = threading.Event()
    allocation = threading.Lock()
    calls = []
    results, errors = [], []

    def overlapping_grade(**kwargs):
        with allocation:
            index = len(calls)
            calls.append(index)
        if index == 0:
            assert second_started.wait(5)
        else:
            second_started.set()
            assert first_finished.wait(10)
        return _grade()

    def submit():
        try:
            result = training.answer_item(train_id, item_id, {"text": "后进先出"})
            results.append(result)
            first_finished.set()
        except Exception as exc:
            errors.append(exc)
            first_finished.set()

    monkeypatch.setattr(training, "grade_subjective_payload", overlapping_grade)
    monkeypatch.setattr(training, "llm_service", lambda: SimpleNamespace(generate=_summary))
    workers = [threading.Thread(target=submit) for _ in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(15)
    assert not any(worker.is_alive() for worker in workers)
    assert not errors
    assert sorted(result["already_answered"] for result in results) == [False, True]
    with db_session() as session:
        assert session.scalar(select(Mastery).where(Mastery.kp_id == kp_id)).attempts == 6


def test_ai_grading_failure_keeps_training_answer_retryable(training_item, monkeypatch):
    train_id, item_id, kp_id = training_item
    monkeypatch.setattr(training, "grade_subjective_payload", lambda **kwargs: ({"detail": "模型不可用"}, 0, "fallback"))
    monkeypatch.setattr(training, "llm_service", lambda: SimpleNamespace(generate=_summary))
    with pytest.raises(LLMError):
        training.answer_item(train_id, item_id, {"text": "后进先出"})
    with db_session() as session:
        assert not session.get(TrainingItem, item_id).answered
        assert session.scalar(select(Mastery).where(Mastery.kp_id == kp_id)).attempts == 5


def test_missing_summary_after_interruption_is_recovered_without_recounting_answer(training_item, monkeypatch):
    train_id, item_id, kp_id = training_item
    monkeypatch.setattr(training, "grade_subjective_payload", _grade)

    def interrupted(**kwargs):
        raise RuntimeError("process interrupted after answer commit")

    monkeypatch.setattr(training, "llm_service", lambda: SimpleNamespace(generate=interrupted))
    with pytest.raises(RuntimeError, match="interrupted"):
        training.answer_item(train_id, item_id, {"text": "后进先出"})
    with db_session() as session:
        assert session.get(TrainingItem, item_id).answered
        assert session.get(TrainingSession, train_id).status == "completed"
        assert not session.get(TrainingSession, train_id).summary_json
    monkeypatch.setattr(training, "llm_service", lambda: SimpleNamespace(generate=_summary))
    assert training.answer_item(train_id, item_id, {"text": "ignored retry"})["already_answered"]
    with db_session() as session:
        assert session.get(TrainingSession, train_id).summary_json["verdict"] == "达标"
        assert session.scalar(select(Mastery).where(Mastery.kp_id == kp_id)).attempts == 6
        assert session.get(TrainingItem, item_id).response_json == {"text": "后进先出"}


def test_failed_ai_summary_can_be_retried_without_changing_mastery(training_item, monkeypatch):
    train_id, item_id, kp_id = training_item
    monkeypatch.setattr(training, "grade_subjective_payload", _grade)

    def unavailable(**kwargs):
        raise LLMError("model unavailable")

    monkeypatch.setattr(training, "llm_service", lambda: SimpleNamespace(generate=unavailable))
    result = training.answer_item(train_id, item_id, {"text": "后进先出"})
    assert result["status"] == "completed"
    with db_session() as session:
        assert session.get(TrainingSession, train_id).summary_json["retryable"]
    monkeypatch.setattr(training, "llm_service", lambda: SimpleNamespace(generate=_summary))
    training.answer_item(train_id, item_id, {"text": "ignored retry"})
    with db_session() as session:
        assert not session.get(TrainingSession, train_id).summary_json.get("retryable")
        assert session.scalar(select(Mastery).where(Mastery.kp_id == kp_id)).attempts == 6
