"""Non-finite grades must be rejected before updating scores or learning."""

import json

import pytest
from sqlalchemy import select

from app.db import db_session
from app.models import Answer, ExamAttempt, Mastery, Question
from app.services.llm import service as llm_service
from app.services.llm.base import LLMResult
from test_attempt_safety import _attempt


class GradeProvider:
    name = "mock"
    model = "nonfinite-grading-regression"

    def __init__(self, grades):
        self.grades = list(grades)
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        if request.purpose == "grade_subjective":
            payload = self.grades.pop(0) if len(self.grades) > 1 else self.grades[0]
        else:
            assert request.purpose == "diagnose"
            payload = {"headline": "检查评分数据", "per_question": []}
        return LLMResult(text=json.dumps(payload), provider=self.name, model=self.model)


def _short_attempt(client, subject_id):
    attempt_id, question_id, kp_id = _attempt(subject_id)
    with db_session() as session:
        question = session.get(Question, question_id)
        question.type = "short"
        question.answer_json = {"model_answer": "栈遵循后进先出。"}
    saved = client.patch(f"/api/attempts/{attempt_id}/answers/{question_id}",
                         json={"response": {"text": "栈在同一端插入和删除。"}})
    assert saved.status_code == 200, saved.text
    return attempt_id, question_id, kp_id


@pytest.mark.parametrize("raw", ["NaN", "Infinity", "-Infinity"])
def test_nonfinite_model_score_repairs_before_committing_grade(client, subject_id, monkeypatch, raw):
    attempt_id, _, kp_id = _short_attempt(client, subject_id)
    provider = GradeProvider([{"score": raw}, {"score": 2.5}])
    monkeypatch.setattr(llm_service, "build_provider", lambda _: provider)
    submitted = client.post(f"/api/attempts/{attempt_id}/submit")
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["score"] == 2.5
    grading_requests = [request for request in provider.requests if request.purpose == "grade_subjective"]
    assert len(grading_requests) == 2
    assert "finite" in grading_requests[1].user
    with db_session() as session:
        mastery = session.scalar(select(Mastery).where(Mastery.kp_id == kp_id))
        assert mastery.attempts == 1
        assert mastery.score == 50
    report = client.get(f"/api/attempts/{attempt_id}/report")
    assert report.status_code == 200, report.text
    assert report.json()["attempt"]["score"] == 2.5


@pytest.mark.parametrize("raw", ["NaN", "Infinity"])
def test_nonfinite_model_confidence_repairs_before_report_serialization(client, subject_id, monkeypatch, raw):
    attempt_id, _, _ = _short_attempt(client, subject_id)
    provider = GradeProvider([{"score": 2.5, "confidence": raw}, {"score": 2.5, "confidence": 0.75}])
    monkeypatch.setattr(llm_service, "build_provider", lambda _: provider)
    submitted = client.post(f"/api/attempts/{attempt_id}/submit")
    assert submitted.status_code == 200, submitted.text
    assert len([request for request in provider.requests if request.purpose == "grade_subjective"]) == 2
    report = client.get(f"/api/attempts/{attempt_id}/report")
    assert report.status_code == 200, report.text
    assert report.json()["questions"][0]["answer"]["feedback"]["confidence"] == 0.75


def test_unrepairable_nonfinite_score_stays_pending_without_mastery(client, subject_id, monkeypatch):
    attempt_id, _, kp_id = _short_attempt(client, subject_id)
    provider = GradeProvider([{"score": "NaN"}])
    monkeypatch.setattr(llm_service, "build_provider", lambda _: provider)
    submitted = client.post(f"/api/attempts/{attempt_id}/submit")
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["grading_status"] == "partial"
    with db_session() as session:
        answer = session.scalar(select(Answer).where(Answer.attempt_id == attempt_id))
        assert answer.needs_review
        assert answer.grading_source == "fallback"
        assert session.scalar(select(Mastery).where(Mastery.kp_id == kp_id)) is None
    report = client.get(f"/api/attempts/{attempt_id}/report")
    assert report.status_code == 200, report.text
    assert report.json()["questions"][0]["answer"]["needs_review"]


@pytest.mark.parametrize("raw", ["NaN", "Infinity", "-Infinity"])
def test_manual_nonfinite_score_is_rejected_without_changing_learning(client, subject_id, raw):
    attempt_id, question_id, kp_id = _attempt(subject_id, status="graded")
    result = client.post(f"/api/attempts/{attempt_id}/answers/{question_id}/grade", json={"score": raw})
    assert result.status_code == 422, result.text
    with db_session() as session:
        assert session.scalar(select(Answer).where(Answer.attempt_id == attempt_id)) is None
        assert session.scalar(select(Mastery).where(Mastery.kp_id == kp_id)) is None
        assert session.get(ExamAttempt, attempt_id).score == 0
