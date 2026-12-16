"""Regressions for critical backend fixes, scoping, and new management endpoints."""

from __future__ import annotations

import re
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.db import db_session
from app.models import (
    ChunkKP,
    Exam,
    Job,
    KnowledgePoint,
    Mastery,
    Material,
    MaterialChunk,
    Subject,
    TrainingSession,
)
from app.parsers import UnsupportedDocument, detect_source_type, parse_document
from app.parsers.pdf import _strip_page_noise
from app.prompting import clear_prompt_cache, load_prompt
from app.services.grading import grade_objective_parts
from app.services.llm.mock import MockProvider

_UNRESOLVED_RE = re.compile(r"\{\{\s*[a-zA-Z_0-9]+\s*\}\}")


def test_all_prompts_render_underscore_and_system_placeholders() -> None:
    clear_prompt_cache()
    samples = {
        "extract_kps": {"chunks": "[0] 线性表"},
        "generate_exam": {
            "kp_names": "线性表",
            "specs": '[{"type":"single","count":1}]',
            "paper_specs": '[{"type":"single","count":1}]',
            "previous_questions": "[]",
            "difficulty": "均衡",
            "instructions": "无",
            "context": "[0] 线性表定义",
        },
        "grade_subjective": {
            "stem": "什么是栈？",
            "points": 5,
            "model_answer": "后进先出的线性表",
            "rubric": "1. 后进先出",
            "response": "LIFO",
        },
        "diagnose": {
            "total": 10,
            "wrong": 2,
            "accuracy": 80,
            "items": "[0] single 错",
        },
        "training_plan": {
            "item_count": 3,
            "targets": "- 线性表",
            "mode": "balanced",
            "context": "[0] 线性表定义",
        },
        "training_summary": {
            "kp_names": "线性表、栈",
            "total": 2,
            "correct": 2,
            "accuracy": 100,
            "items": "[1] 正确",
        },
        "review_exam": {
            "question_count": 3,
            "last_question_index": 2,
            "questions": "[]",
            "context": "[0] 原文",
        },
        "review_rubric_scope": {
            "questions": "[]",
            "criteria": "[]",
        },
    }

    for key, values in samples.items():
        prompt = load_prompt(key)
        system_out, user_out = prompt.render_parts(**values)
        assert not _UNRESOLVED_RE.search(system_out), f"unresolved in {key} system: {system_out}"
        assert not _UNRESOLVED_RE.search(user_out), f"unresolved in {key} user: {user_out}"

    # Spot-check previously broken underscore & SYSTEM placeholders.
    gen_sys, gen_user = load_prompt("generate_exam").render_parts(**samples["generate_exam"])
    assert "线性表" in gen_user and "previous_questions" not in gen_user
    assert gen_sys
    plan_sys, _ = load_prompt("training_plan").render_parts(**samples["training_plan"])
    assert "数量严格等于 3 项" in plan_sys
    _, grade_user = load_prompt("grade_subjective").render_parts(**samples["grade_subjective"])
    assert "后进先出的线性表" in grade_user


def test_fractional_fill_question_awards_exact_full_marks() -> None:
    correct, score, _feedback = grade_objective_parts(
        qtype="fill",
        points=3.2,
        answer={"blanks": [["O(1)"], ["链表"]]},
        response={"blanks": ["O(1)", "链表"]},
    )
    assert correct is True
    assert score == pytest.approx(3.2)


def test_mock_diagnose_normalizes_percentage_accuracy() -> None:
    provider = MockProvider()
    result = provider._diagnose({"accuracy": 40.0, "items": []})
    assert "4000%" not in result["overall"]
    assert "40%" in result["overall"]
    assert "结构性缺口" in result["headline"]

    summary = provider._training_summary({"total": 2, "correct": 2, "kp_names": ["栈", "栈", "队列"]})
    assert summary["mastered"] == ["栈", "队列"]


def test_overview_scopes_by_subject_and_ranks_weakest_properly(client) -> None:
    space_a = client.post("/api/subjects", json={"name": f"范围A-{uuid4().hex[:8]}"}).json()
    space_b = client.post("/api/subjects", json={"name": f"范围B-{uuid4().hex[:8]}"}).json()
    try:
        with db_session() as session:
            mat = Material(subject_id=space_a["id"], title="A资料", status="ready")
            weak_high = KnowledgePoint(subject_id=space_a["id"], name="高权薄弱", importance=0.9)
            strong_low = KnowledgePoint(subject_id=space_a["id"], name="低权已稳", importance=0.2)
            session.add_all([mat, weak_high, strong_low])
            session.flush()
            session.add_all([
                Mastery(subject_id=space_a["id"], kp_id=weak_high.id, attempts=3, correct=1, score=35.0),
                Mastery(subject_id=space_a["id"], kp_id=strong_low.id, attempts=3, correct=3, score=95.0),
            ])

        ov_a = client.get("/api/stats/overview", params={"subject_id": space_a["id"]}).json()
        ov_b = client.get("/api/stats/overview", params={"subject_id": space_b["id"]}).json()
        assert ov_a["material_count"] == 1
        assert ov_b["material_count"] == 0
        assert ov_a["kp_count"] == 2
        assert ov_b["kp_count"] == 0
        assert ov_a["weakest"][0]["kp_name"] == "高权薄弱"
    finally:
        client.delete(f"/api/subjects/{space_a['id']}")
        client.delete(f"/api/subjects/{space_b['id']}")


def test_subject_and_material_update_and_training_delete(client) -> None:
    created = client.post("/api/subjects", json={"name": f"空间原名-{uuid4().hex[:6]}"})
    assert created.status_code == 201
    space = created.json()
    try:
        patched = client.patch(
            f"/api/subjects/{space['id']}",
            json={"name": f"空间新名-{uuid4().hex[:6]}", "color": "#d4502a"},
        )
        assert patched.status_code == 200
        assert patched.json()["color"] == "#D4502A"

        bad_color = client.patch(f"/api/subjects/{space['id']}", json={"color": "red"})
        assert bad_color.status_code == 422

        paste = client.post(
            "/api/materials/paste",
            json={
                "subject_id": space["id"],
                "title": "旧资料名",
                "text": "二叉树每个节点最多有两个子节点，分为左子树和右子树。顺序存储适合完全二叉树。",
            },
        )
        assert paste.status_code == 201
        material = paste.json()

        renamed = client.patch(f"/api/materials/{material['id']}", json={"title": "新资料名"})
        assert renamed.status_code == 200
        assert renamed.json()["title"] == "新资料名"

        detail = client.get(f"/api/materials/{material['id']}").json()
        assert detail["knowledge_points"]
        assert any(kp["chunk_count"] >= 1 for kp in detail["knowledge_points"])

        with db_session() as session:
            train = TrainingSession(subject_id=space["id"], status="failed")
            session.add(train)
            session.flush()
            job = Job(kind="training_plan", ref_id=train.id, status="queued")
            session.add(job)
            session.flush()
            train_id, job_id = train.id, job.id

        deleted = client.delete(f"/api/training/sessions/{train_id}")
        assert deleted.status_code == 204
        assert client.get(f"/api/training/sessions/{train_id}").status_code == 404
        with db_session() as session:
            assert session.get(Job, job_id) is None
    finally:
        client.delete(f"/api/subjects/{space['id']}")


def test_deleting_material_and_exam_cleans_associated_jobs(client, subject_id) -> None:
    with db_session() as session:
        mat = Material(subject_id=subject_id, title="待删资料", status="pending")
        exam = Exam(subject_id=subject_id, title="待删试卷", status="generating")
        session.add_all([mat, exam])
        session.flush()
        mat_job = Job(kind="ingest", ref_id=mat.id, status="queued")
        exam_job = Job(kind="create_exam", ref_id=exam.id, status="queued")
        session.add_all([mat_job, exam_job])
        session.flush()
        mat_id, exam_id, mat_job_id, exam_job_id = mat.id, exam.id, mat_job.id, exam_job.id

    assert client.delete(f"/api/materials/{mat_id}").status_code == 204
    assert client.delete(f"/api/exams/{exam_id}").status_code == 204
    with db_session() as session:
        assert session.get(Job, mat_job_id) is None
        assert session.get(Job, exam_job_id) is None


def test_parsers_reject_legacy_office_and_preserve_docx_table_values(tmp_path: Path) -> None:
    for ext in ("a.doc", "b.ppt", "c.xls"):
        with pytest.raises(UnsupportedDocument):
            detect_source_type(ext)

    assert _strip_page_noise("第 1 页\n正文第一行\n第2/10页\n正文第二行") == "正文第一行\n正文第二行"

    from docx import Document

    doc = Document()
    table = doc.add_table(rows=2, cols=3)
    for col, value in enumerate(["X", "Y", "Z"]):
        table.cell(0, col).text = value
    for col, value in enumerate(["1", "0", "1"]):
        table.cell(1, col).text = value
    path = tmp_path / "truth.docx"
    doc.save(str(path))

    parsed = parse_document(path, "docx")
    text = "\n".join(block.text for block in parsed.blocks)
    assert "1 ｜ 0 ｜ 1" in text


def test_security_headers_present(client) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.headers.get("x-content-type-options") == "nosniff"
    assert response.headers.get("x-frame-options") == "DENY"
    assert response.headers.get("referrer-policy") == "same-origin"
