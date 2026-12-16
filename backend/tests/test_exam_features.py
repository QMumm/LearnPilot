from __future__ import annotations

from io import BytesIO

import pdfplumber

from app.db import db_session
from app.models import Exam, Question
from app.schemas import ExamCreate
from app.services import exam_gen


def test_gaokao_math_preset_persists_exact_question_structure(subject_id) -> None:
    payload = ExamCreate(
        subject_id=subject_id,
        specs=[{"type": "single", "count": 1, "points": 5}],
        exam_preset="gaokao_math_new",
    )
    exam_id = exam_gen.create_exam(payload)
    try:
        with db_session() as session:
            exam = session.get(Exam, exam_id)
            assert exam is not None
            specs = exam.config_json["specs"]
            assert [(item["type"], item["count"]) for item in specs] == [
                ("single", 8), ("multiple", 3), ("fill", 3), ("calc", 6)
            ]
            assert sum(item["count"] for item in specs) == 20
            assert exam.config_json["exam_preset"] == "gaokao_math_new"
            session.delete(exam)
    finally:
        # The exam has no dependent questions in this test; the delete above
        # is enough on both SQLite and PostgreSQL.
        pass


def test_ready_exam_can_download_question_pdf(client, subject_id) -> None:
    with db_session() as session:
        exam = Exam(
            subject_id=subject_id,
            title="高考数学模拟卷",
            status="ready",
            total_points=10,
            question_count=1,
            config_json={"instructions": "请写出必要步骤。"},
        )
        session.add(exam)
        session.flush()
        session.add(Question(
            exam_id=exam.id,
            ordinal=1,
            type="single",
            stem="若函数 f(x)=x，则 f(2) 等于？",
            options_json=[
                {"key": "A", "text": "1"},
                {"key": "B", "text": "2"},
                {"key": "C", "text": "3"},
                {"key": "D", "text": "4"},
            ],
            points=10,
            answer_json={"value": "B", "note": "PRIVATE_ANSWER_SENTINEL"},
            explanation="PRIVATE_EXPLANATION_SENTINEL",
            rubric_json=[{"text": "PRIVATE_RUBRIC_SENTINEL", "points": 10}],
        ))
        exam_id = exam.id

    response = client.get(f"/api/exams/{exam_id}/pdf")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/pdf")
    assert response.headers["content-disposition"].startswith("attachment;")
    assert response.content.startswith(b"%PDF-")
    assert response.headers["cache-control"] == "no-store"
    with pdfplumber.open(BytesIO(response.content)) as pdf:
        text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    assert "高考数学模拟卷" in text
    assert "请写出必要步骤。" in text
    assert "f(2)" in text
    assert "第 1 页" in text
    assert "PRIVATE_" not in text

    with db_session() as session:
        exam = session.get(Exam, exam_id)
        assert exam is not None
        session.delete(exam)


def test_pdf_download_rejects_missing_unfinished_and_empty_exams(client, subject_id) -> None:
    assert client.get("/api/exams/nonexistent/pdf").status_code == 404
    with db_session() as session:
        unfinished = Exam(subject_id=subject_id, title="生成中", status="generating")
        empty = Exam(subject_id=subject_id, title="空白卷", status="ready")
        session.add_all([unfinished, empty])
        session.flush()
        ids = [unfinished.id, empty.id]
    try:
        for exam_id in ids:
            assert client.get(f"/api/exams/{exam_id}/pdf").status_code == 409
    finally:
        with db_session() as session:
            for exam_id in ids:
                session.delete(session.get(Exam, exam_id))


def test_pdf_keeps_question_and_options_on_the_same_page(client, subject_id) -> None:
    with db_session() as session:
        exam = Exam(subject_id=subject_id, title="分页检查", status="ready", question_count=12)
        session.add(exam)
        session.flush()
        exam_id = exam.id
        for ordinal in range(1, 13):
            session.add(Question(
                exam_id=exam_id, ordinal=ordinal, type="single",
                stem=f"QUESTION_{ordinal}_STEM 阅读以下材料，选择正确的选项。\n" + "函数的定义域为自变量的取值范围。" * 3,
                options_json=[{"key": key, "text": f"CHOICE_{ordinal}_{key}"} for key in "ABCD"],
                points=5,
            ))
    try:
        response = client.get(f"/api/exams/{exam_id}/pdf")
        assert response.status_code == 200
        with pdfplumber.open(BytesIO(response.content)) as pdf:
            pages = [page.extract_text() or "" for page in pdf.pages]
        assert len(pages) > 1
        for ordinal in range(1, 13):
            page = next(text for text in pages if f"QUESTION_{ordinal}_STEM" in text)
            assert all(f"CHOICE_{ordinal}_{key}" in page for key in "ABCD"), f"Question {ordinal} was split"
    finally:
        with db_session() as session:
            session.delete(session.get(Exam, exam_id))
