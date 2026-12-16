"""Regression coverage for issues missed by the improvements audit."""

import pytest

from app.db import db_session
from app.models import Answer, Exam, ExamAttempt, Question


@pytest.mark.parametrize("earned", [1.0, 40.0, 99.0])
def test_submitted_exam_diagnosis_uses_percentage_units(client, subject_id, earned):
    with db_session() as session:
        exam = Exam(subject_id=subject_id, title="诊断百分比边界", status="ready",
                    question_count=2, total_points=100)
        session.add(exam)
        session.flush()
        right = Question(exam_id=exam.id, ordinal=1, type="single", stem="答对的题",
                         points=earned, answer_json={"value": "A"})
        wrong = Question(exam_id=exam.id, ordinal=2, type="single", stem="答错的题",
                         points=100 - earned, answer_json={"value": "A"})
        attempt = ExamAttempt(exam_id=exam.id, status="in_progress", max_score=100)
        session.add_all([right, wrong, attempt])
        session.flush()
        exam_id, attempt_id = exam.id, attempt.id
        session.add_all([
            Answer(attempt_id=attempt_id, question_id=right.id, response_json={"value": "A"}),
            Answer(attempt_id=attempt_id, question_id=wrong.id, response_json={"value": "B"}),
        ])
    try:
        submitted = client.post(f"/api/attempts/{attempt_id}/submit")
        assert submitted.status_code == 200, submitted.text
        assert submitted.json()["status"] == "graded"
        assert submitted.json()["accuracy"] == pytest.approx(earned / 100)
        with db_session() as session:
            diagnosis = session.get(ExamAttempt, attempt_id).report_json
        assert f"正确率 {earned:.0f}%" in diagnosis["overall"]
        if earned < 60:
            assert "结构性缺口" in diagnosis["headline"]
    finally:
        assert client.delete(f"/api/exams/{exam_id}").status_code == 204
