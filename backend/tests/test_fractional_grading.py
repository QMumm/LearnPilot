"""Fractional question maxima must survive automatic subjective grading."""

from types import SimpleNamespace

import pytest

from app.db import db_session
from app.models import Answer, Exam, ExamAttempt, Question
from app.services import grading
from app.services.llm.contracts import SubjectiveGrade


@pytest.mark.parametrize("points", [0.2, 4.2, 4.8, 77 / 6])
def test_subjective_full_marks_preserve_fractional_maximum(points):
    service = SimpleNamespace(generate=lambda **_: SubjectiveGrade(score=points))
    feedback, score, source = grading.grade_subjective_payload(
        stem="说明计算过程。", points=points, answer_json={}, rubric_json=[],
        response="完整计算过程。", service=service,
    )
    assert source == "ai"
    assert score == points
    assert feedback["score"] == feedback["max"] == points


@pytest.mark.parametrize(("points", "model_score", "expected"), [
    (4.8, 4.79, 4.8), (4.2, 4.19, 4), (5, 3.26, 3.5), (4.2, 8, 4.2), (4.2, -1, 0),
])
def test_subjective_partial_rounding_stays_within_question_bounds(points, model_score, expected):
    service = SimpleNamespace(generate=lambda **_: SubjectiveGrade(score=model_score))
    feedback, score, _ = grading.grade_subjective_payload(
        stem="说明计算过程。", points=points, answer_json={}, rubric_json=[],
        response="部分计算过程。", service=service,
    )
    assert score == expected
    assert 0 <= feedback["score"] <= points


def test_gaokao_calculation_full_marks_do_not_exceed_paper_total(client, subject_id, monkeypatch):
    points = 77 / 6
    service = SimpleNamespace(generate=lambda **kwargs: SubjectiveGrade(score=kwargs["points"]))
    monkeypatch.setattr(grading, "llm_service", lambda: service)
    with db_session() as session:
        exam = Exam(subject_id=subject_id, title="高考预设分值回归", status="ready",
                    question_count=7, total_points=150)
        session.add(exam)
        session.flush()
        questions = [Question(exam_id=exam.id, ordinal=index, type="calc", stem="说明计算过程。",
                              points=points, answer_json={"model_answer": "完整计算过程。"})
                     for index in range(1, 7)]
        questions.append(Question(exam_id=exam.id, ordinal=7, type="single", stem="其它题目合计",
                                  points=73, answer_json={"value": "A"}))
        attempt = ExamAttempt(exam_id=exam.id, status="in_progress", max_score=150)
        session.add_all([*questions, attempt])
        session.flush()
        exam_id, attempt_id = exam.id, attempt.id
        session.add_all([Answer(attempt_id=attempt.id, question_id=question.id,
                                response_json={"text": "完整计算过程。"} if question.type == "calc" else {"value": "A"})
                         for question in questions])
    try:
        response = client.post(f"/api/attempts/{attempt_id}/submit")
        assert response.status_code == 200, response.text
        attempt = response.json()
        assert attempt["status"] == "graded"
        assert attempt["score"] == attempt["max_score"] == 150
        assert attempt["accuracy"] == 1
        report = client.get(f"/api/attempts/{attempt_id}/report").json()
        for item in report["questions"]:
            assert item["answer"]["score"] <= item["question"]["points"]
    finally:
        with db_session() as session:
            session.delete(session.get(Exam, exam_id))
