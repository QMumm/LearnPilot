"""Regression coverage for submission boundaries and objective-only learning."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.db import db_session
from app.models import Answer, Exam, ExamAttempt, KnowledgePoint, Mastery, Question


def _attempt(subject_id: str, *, status: str = "in_progress") -> tuple[str, str, str]:
    with db_session() as session:
        kp = KnowledgePoint(subject_id=subject_id, name=f"栈与队列-{uuid.uuid4().hex}")
        session.add(kp)
        session.flush()
        exam = Exam(subject_id=subject_id, title="纯客观题回归卷", status="ready", question_count=1, total_points=5)
        session.add(exam)
        session.flush()
        question = Question(
            exam_id=exam.id, ordinal=1, type="single", stem="栈采用哪种顺序？",
            options_json=[{"key": "A", "text": "后进先出"}, {"key": "B", "text": "先进先出"}],
            answer_json={"value": "A"}, explanation="栈采用后进先出。", points=5,
            kp_ids_json=[kp.id],
        )
        attempt = ExamAttempt(exam_id=exam.id, status=status, max_score=5)
        session.add_all([question, attempt])
        session.flush()
        return attempt.id, question.id, kp.id


def test_unsubmitted_report_does_not_expose_answers(client, subject_id) -> None:
    attempt_id, _, _ = _attempt(subject_id)
    response = client.get(f"/api/attempts/{attempt_id}/report")
    assert response.status_code == 409, response.text
    assert "questions" not in response.json()


def test_reopening_in_progress_attempt_returns_saved_answers(client, subject_id) -> None:
    attempt_id, question_id, _ = _attempt(subject_id)
    with db_session() as session:
        attempt = session.get(ExamAttempt, attempt_id)
        assert attempt is not None
        exam_id = attempt.exam_id

    saved = client.patch(
        f"/api/attempts/{attempt_id}/answers/{question_id}",
        json={"response": {"value": "B"}},
    )
    assert saved.status_code == 200, saved.text

    reopened = client.post(f"/api/exams/{exam_id}/attempts")
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["attempt"]["id"] == attempt_id
    assert reopened.json()["answers"] == [
        {
            "question_id": question_id,
            "response": {"value": "B"},
            "is_correct": None,
            "score": None,
            "grading_source": "",
            "needs_review": False,
            "feedback": {},
        }
    ]


@pytest.mark.parametrize("status", ["submitted", "grading", "grading_failed", "graded"])
def test_submitted_answers_cannot_be_changed(client, subject_id, status) -> None:
    attempt_id, question_id, _ = _attempt(subject_id, status=status)
    response = client.patch(
        f"/api/attempts/{attempt_id}/answers/{question_id}", json={"response": {"value": "B"}},
    )
    assert response.status_code == 409, response.text
    with db_session() as session:
        assert session.scalar(select(Answer).where(Answer.attempt_id == attempt_id)) is None


def test_objective_submission_updates_learning_and_is_idempotent(client, subject_id) -> None:
    attempt_id, question_id, kp_id = _attempt(subject_id)
    saved = client.patch(
        f"/api/attempts/{attempt_id}/answers/{question_id}", json={"response": {"value": "B"}},
    )
    assert saved.status_code == 200, saved.text
    submitted = client.post(f"/api/attempts/{attempt_id}/submit")
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "graded"
    report = client.get(f"/api/attempts/{attempt_id}/report")
    assert report.status_code == 200, report.text
    assert report.json()["headline"]
    assert report.json()["tag_distribution"]
    with db_session() as session:
        mastery = session.scalar(select(Mastery).where(Mastery.kp_id == kp_id))
        assert mastery is not None, "纯客观题交卷也必须更新掌握度"
        assert mastery.attempts == 1
        assert mastery.score == 0
    assert client.post(f"/api/attempts/{attempt_id}/submit").status_code == 200
    with db_session() as session:
        mastery = session.scalar(select(Mastery).where(Mastery.kp_id == kp_id))
        assert mastery.attempts == 1


def test_manual_grade_rejects_a_question_from_another_exam(client, subject_id) -> None:
    attempt_id, _, _ = _attempt(subject_id, status="graded")
    _, other_question_id, _ = _attempt(subject_id, status="graded")
    response = client.post(
        f"/api/attempts/{attempt_id}/answers/{other_question_id}/grade", json={"score": 5},
    )
    assert response.status_code == 400, response.text


def test_manual_grade_rejects_an_unsubmitted_attempt(client, subject_id) -> None:
    attempt_id, question_id, _ = _attempt(subject_id)
    response = client.post(
        f"/api/attempts/{attempt_id}/answers/{question_id}/grade", json={"score": 5},
    )
    assert response.status_code == 400, response.text


def test_manual_correction_preserves_later_mastery_samples(client, subject_id) -> None:
    from app.services.grading import bump_mastery

    attempt_id, question_id, kp_id = _attempt(subject_id)
    client.patch(f"/api/attempts/{attempt_id}/answers/{question_id}", json={"response": {"value": "B"}})
    submitted = client.post(f"/api/attempts/{attempt_id}/submit")
    assert submitted.status_code == 200, submitted.text
    with db_session() as session:
        bump_mastery(session, subject_id, kp_id, 0.5)
    for _ in range(2):
        corrected = client.post(
            f"/api/attempts/{attempt_id}/answers/{question_id}/grade", json={"score": 5},
        )
        assert corrected.status_code == 200, corrected.text
        assert corrected.json()["score"] == 5
    with db_session() as session:
        mastery = session.scalar(select(Mastery).where(Mastery.kp_id == kp_id))
        assert mastery.attempts == 2
        assert mastery.correct == 1
        assert mastery.score == 85
        assert [sample["s"] for sample in mastery.trend_json] == [100, 85]
    report = client.get(f"/api/attempts/{attempt_id}/report").json()
    assert report["tag_distribution"] == {}
    corrected = client.post(
        f"/api/attempts/{attempt_id}/answers/{question_id}/grade", json={"score": 0},
    )
    assert corrected.status_code == 200, corrected.text
    with db_session() as session:
        mastery = session.scalar(select(Mastery).where(Mastery.kp_id == kp_id))
        assert mastery.attempts == 2
        assert mastery.correct == 0
        assert mastery.score == 15
        assert [sample["s"] for sample in mastery.trend_json] == [0, 15]


def test_legacy_correction_does_not_replay_historical_mastery(client, subject_id) -> None:
    from app.services.grading import bump_mastery

    attempt_id, question_id, kp_id = _attempt(subject_id)
    with db_session() as session:
        attempt = session.get(ExamAttempt, attempt_id)
        other = Question(
            exam_id=attempt.exam_id, ordinal=2, type="single", stem="队列采用哪种顺序？",
            options_json=[{"key": "A", "text": "先进先出"}],
            answer_json={"value": "A"}, points=5, kp_ids_json=[kp_id],
        )
        session.add(other)
        session.flush()
        other_id = other.id
    for qid, value in [(question_id, "B"), (other_id, "A")]:
        saved = client.patch(f"/api/attempts/{attempt_id}/answers/{qid}", json={"response": {"value": value}})
        assert saved.status_code == 200, saved.text
    assert client.post(f"/api/attempts/{attempt_id}/submit").status_code == 200
    with db_session() as session:
        bump_mastery(session, subject_id, kp_id, 0.5)
        # Simulate a real pre-upgrade DB: recorded mastery survives, but its
        # already-scored answers have no per-answer sample-position metadata.
        for answer in session.scalars(select(Answer).where(Answer.attempt_id == attempt_id)):
            answer.ai_feedback_json = {
                key: value for key, value in answer.ai_feedback_json.items()
                if key != "_mastery_applied"
            }
        mastery = session.scalar(select(Mastery).where(Mastery.kp_id == kp_id))
        before = (mastery.attempts, mastery.correct, mastery.score, list(mastery.trend_json))
    for score in [5, 5, 0]:
        corrected = client.post(
            f"/api/attempts/{attempt_id}/answers/{question_id}/grade", json={"score": score},
        )
        assert corrected.status_code == 200, corrected.text
        assert corrected.json()["score"] == score + 5
        with db_session() as session:
            mastery = session.scalar(select(Mastery).where(Mastery.kp_id == kp_id))
            after = (mastery.attempts, mastery.correct, mastery.score, list(mastery.trend_json))
            assert after == before, "缺少旧样本位置时保留已有掌握度，不能重播旧答案"
            other_answer = session.scalar(select(Answer).where(
                Answer.attempt_id == attempt_id, Answer.question_id == other_id,
            ))
            assert other_answer.score == 5


def test_pending_subjective_grade_does_not_lower_mastery(client, subject_id, monkeypatch) -> None:
    from app.services import grading
    from app.services.llm import LLMError

    class UnavailableModel:
        def generate(self, **kwargs):
            raise LLMError("offline test failure")

    attempt_id, question_id, kp_id = _attempt(subject_id)
    with db_session() as session:
        question = session.get(Question, question_id)
        question.type = "short"
        question.answer_json = {"model_answer": "栈是后进先出的线性结构。"}
        question.rubric_json = [{"point": "后进先出", "weight": 1}]
        session.add(question)
    client.patch(f"/api/attempts/{attempt_id}/answers/{question_id}", json={"response": {"text": "栈是后进先出"}})
    monkeypatch.setattr(grading, "llm_service", lambda: UnavailableModel())
    response = client.post(f"/api/attempts/{attempt_id}/submit")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "graded"
    assert response.json()["grading_status"] == "partial"
    with db_session() as session:
        assert session.scalar(select(Mastery).where(Mastery.kp_id == kp_id)) is None
    report = client.get(f"/api/attempts/{attempt_id}/report").json()
    assert report["tag_distribution"] == {}

    corrected = client.post(
        f"/api/attempts/{attempt_id}/answers/{question_id}/grade", json={"score": 5},
    )
    assert corrected.status_code == 200, corrected.text
    assert corrected.json()["grading_status"] == "done"
    with db_session() as session:
        mastery = session.scalar(select(Mastery).where(Mastery.kp_id == kp_id))
        assert mastery is not None
        assert mastery.attempts == 1
        assert mastery.score == 100


def test_duplicate_submit_during_grading_does_not_enqueue_again(client, subject_id, monkeypatch) -> None:
    from app.services import jobs

    attempt_id, _, _ = _attempt(subject_id, status="grading")
    enqueued = []
    monkeypatch.setattr(jobs.runner, "dispatch_staged", lambda *args: enqueued.append(args))
    response = client.post(f"/api/attempts/{attempt_id}/submit")
    assert response.status_code == 200, response.text
    assert enqueued == []


def test_manual_grade_keeps_other_unreviewed_questions_partial(client, subject_id) -> None:
    attempt_id, question_id, kp_id = _attempt(subject_id, status="graded")
    with db_session() as session:
        attempt = session.get(ExamAttempt, attempt_id)
        pending = Question(
            exam_id=attempt.exam_id, ordinal=2, type="short", stem="解释队列的特点。",
            answer_json={"model_answer": "先进先出"}, points=5, kp_ids_json=[kp_id],
        )
        session.add(pending)
        session.flush()
        session.add(Answer(
            attempt_id=attempt_id, question_id=pending.id, score=0,
            needs_review=True, grading_source="fallback",
        ))
    response = client.post(
        f"/api/attempts/{attempt_id}/answers/{question_id}/grade", json={"score": 5},
    )
    assert response.status_code == 200, response.text
    assert response.json()["grading_status"] == "partial"
    assert response.json()["max_score"] == 10
    assert response.json()["accuracy"] == 0.5


@pytest.mark.parametrize("status", ["in_progress", "graded"])
def test_regeneration_cannot_destroy_existing_attempts(client, subject_id, status) -> None:
    attempt_id, question_id, _ = _attempt(subject_id, status=status)
    with db_session() as session:
        attempt = session.get(ExamAttempt, attempt_id)
        exam_id = attempt.exam_id
    response = client.post(f"/api/exams/{exam_id}/regenerate")
    assert response.status_code == 409, response.text
    with db_session() as session:
        assert session.get(ExamAttempt, attempt_id) is not None
        assert session.get(Question, question_id) is not None
        assert session.get(Exam, exam_id).status == "ready"
