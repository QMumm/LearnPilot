"""Independent review of shared-learning writes across different job claims."""

from datetime import timedelta
import threading

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import db_session
from app.job_context import job_execution
from app.models import Job, Mastery, utcnow
from app.services.grading import bump_mastery


@pytest.mark.parametrize("existing", [False, True])
def test_different_claims_preserve_both_mastery_samples(client, subject_id, monkeypatch, existing):
    with db_session() as session:
        kp_id = f"review-concurrency-kp-{existing}"
        mastery = Mastery(subject_id=subject_id, kp_id=kp_id, score=50, attempts=1, correct=0) if existing else None
        claims = [Job(kind="test", ref_id=f"review-{index}", status="running", worker_id=f"review-token-{index}", lease_until=utcnow() + timedelta(seconds=90)) for index in range(2)]
        session.add_all([*([mastery] if mastery else []), *claims])
        session.flush()
        job_ids = [job.id for job in claims]

    original = Session.scalar
    loaded = threading.Event()
    read_lock = threading.Lock()
    reads = 0
    errors = []

    def synchronized_scalar(session, statement, *args, **kwargs):
        nonlocal reads
        value = original(session, statement, *args, **kwargs)
        if any(item.get("entity") is Mastery for item in getattr(statement, "column_descriptions", [])):
            with read_lock:
                reads += 1
                if reads >= 2:
                    loaded.set()
            # A correct lock serializes the second reader; the first must be
            # allowed to finish when its competitor is blocked by that lock.
            loaded.wait(timeout=0.5)
        return value

    monkeypatch.setattr(Session, "scalar", synchronized_scalar)

    def update_sample(index):
        try:
            with job_execution(job_ids[index], f"review-token-{index}"):
                with db_session() as session:
                    bump_mastery(session, subject_id, kp_id, 1.0)
        except BaseException as exc:
            errors.append(exc)

    workers = [threading.Thread(target=update_sample, args=(index,)) for index in range(2)]
    try:
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=8)
        assert not any(worker.is_alive() for worker in workers)
        assert not errors, errors
        with db_session() as session:
            row = original(session, select(Mastery).where(Mastery.subject_id == subject_id, Mastery.kp_id == kp_id))
            assert row.attempts == (3 if existing else 2), "Both independent learning samples must be recorded"
            assert row.score == (75.5 if existing else 100)
            assert row.correct == 2
    finally:
        with db_session() as session:
            row = original(session, select(Mastery).where(Mastery.subject_id == subject_id, Mastery.kp_id == kp_id))
            if row is not None:
                session.delete(row)
            for job_id in job_ids:
                session.delete(session.get(Job, job_id))


def test_concurrent_manual_corrections_keep_sample_markers(client, subject_id, monkeypatch):
    from app.models import Answer, Exam, ExamAttempt, KnowledgePoint, Question
    from app.services import grading
    from uuid import uuid4

    with db_session() as session:
        kp = KnowledgePoint(subject_id=subject_id, name=f"concurrent-correction-{uuid4().hex}")
        exam = Exam(subject_id=subject_id, title="concurrent-correction", status="ready")
        session.add_all([kp, exam])
        session.flush()
        attempt = ExamAttempt(exam_id=exam.id, status="graded", grading_status="done")
        questions = [Question(exam_id=exam.id, ordinal=index + 1, type="single", stem=f"题目{index}", points=5, kp_ids_json=[kp.id]) for index in range(2)]
        session.add_all([attempt, *questions])
        session.flush()
        answers = [Answer(attempt_id=attempt.id, question_id=question.id, score=0, is_correct=False,
                          ai_feedback_json={"_mastery_applied": {kp.id: {"ratio": 0.0, "sample": index + 1}}}) for index, question in enumerate(questions)]
        mastery = Mastery(subject_id=subject_id, kp_id=kp.id, score=0, attempts=2, correct=0,
                          trend_json=[{"t": "first", "s": 0}, {"t": "second", "s": 0}])
        session.add_all([*answers, mastery])
        session.flush()
        attempt_id, exam_id, kp_id, mastery_id = attempt.id, exam.id, kp.id, mastery.id
        question_ids = [question.id for question in questions]
        answer_ids = [answer.id for answer in answers]

    original_get = Session.get
    seen = 0
    read_lock = threading.Lock()
    both = threading.Event()

    def delayed_attempt_read(session, entity, key, *args, **kwargs):
        nonlocal seen
        result = original_get(session, entity, key, *args, **kwargs)
        if entity is ExamAttempt and key == attempt_id and not session.info.get("review-delayed"):
            session.info["review-delayed"] = True
            with read_lock:
                seen += 1
                if seen >= 2:
                    both.set()
            both.wait(timeout=0.5)
        return result

    monkeypatch.setattr(Session, "get", delayed_attempt_read)
    monkeypatch.setattr(grading, "_diagnose", lambda *args: {"per_question": [], "advice": []})
    errors = []

    def correct(index):
        try:
            grading.apply_manual_grade(attempt_id, question_ids[index], 5)
        except BaseException as exc:
            errors.append(exc)

    workers = [threading.Thread(target=correct, args=(index,)) for index in range(2)]
    try:
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=8)
        assert not errors, errors
        assert not any(worker.is_alive() for worker in workers)
        with db_session() as session:
            mastery = original_get(session, Mastery, mastery_id)
            assert (mastery.attempts, mastery.correct, mastery.score) == (2, 2, 100)
            assert [item["s"] for item in mastery.trend_json] == [100, 100]
            assert original_get(session, ExamAttempt, attempt_id).score == 10
            for index, answer_id in enumerate(answer_ids):
                answer = original_get(session, Answer, answer_id)
                assert answer.ai_feedback_json["_mastery_applied"][kp_id] == {"ratio": 1.0, "sample": index + 1}
    finally:
        with db_session() as session:
            session.delete(original_get(session, Exam, exam_id))
            session.delete(original_get(session, Mastery, mastery_id))
            session.delete(original_get(session, KnowledgePoint, kp_id))


def test_slower_manual_diagnosis_cannot_overwrite_newer_scores_report(client, subject_id, monkeypatch):
    from app.models import Answer, ErrorTag, Exam, ExamAttempt, Question
    from app.services import grading

    with db_session() as session:
        exam = Exam(subject_id=subject_id, title="slow-diagnosis", status="ready")
        session.add(exam)
        session.flush()
        attempt = ExamAttempt(exam_id=exam.id, status="graded", grading_status="done")
        questions = [Question(exam_id=exam.id, ordinal=index + 1, type="single", stem=f"题目{index}", points=5) for index in range(2)]
        session.add_all([attempt, *questions])
        session.flush()
        session.add_all([Answer(attempt_id=attempt.id, question_id=question.id, score=0, is_correct=False) for question in questions])
        attempt_id, exam_id = attempt.id, exam.id
        question_ids = [question.id for question in questions]

    slow_started = threading.Event()
    release_slow = threading.Event()
    errors = []

    def delayed_diagnosis(_service, attempt, _questions, _answers, _kp_names):
        score = attempt.score
        if score == 5:
            slow_started.set()
            assert release_slow.wait(timeout=5)
        return {"headline": f"Score snapshot: {score}", "overall": str(score), "advice": [],
                "per_question": ([{"question_index": 1, "primary_tag": "知识缺口"}] if score == 5 else [])}

    monkeypatch.setattr(grading, "_diagnose", delayed_diagnosis)

    def correct_slow():
        try:
            grading.apply_manual_grade(attempt_id, question_ids[0], 5)
        except BaseException as exc:
            errors.append(exc)

    worker = threading.Thread(target=correct_slow)
    try:
        worker.start()
        assert slow_started.wait(timeout=5)
        grading.apply_manual_grade(attempt_id, question_ids[1], 5)
        release_slow.set()
        worker.join(timeout=6)
        assert not worker.is_alive()
        assert not errors, errors
        with db_session() as session:
            attempt = session.get(ExamAttempt, attempt_id)
            assert attempt.score == 10
            assert attempt.report_json["headline"] == "Score snapshot: 10.0"
            answer_ids = list(session.scalars(select(Answer.id).where(Answer.attempt_id == attempt_id)))
            assert not list(session.scalars(select(ErrorTag).where(ErrorTag.answer_id.in_(answer_ids))))
    finally:
        release_slow.set()
        worker.join(timeout=6)
        with db_session() as session:
            session.delete(session.get(Exam, exam_id))
