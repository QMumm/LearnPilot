"""Regression tests for second-pass backend audit fixes."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from app.db import db_session
from app.models import (
    Answer,
    Exam,
    ExamAttempt,
    Job,
    KnowledgePoint,
    Mastery,
    Material,
    Question,
    ReviewCard,
    TrainingItem,
    TrainingSession,
    utcnow,
)
from app.parsers.pptx import parse_pptx
from app.services import exam_gen, grading, ingest, jobs, review, training
from app.services.llm import LLMError, LLMRequest, LLMResult
from app.services.llm.base import LLMOutputError
from app.services.llm.deepseek import DeepSeekProvider
from app.services.llm.mock import MockProvider
from app.services.llm.service import extract_json


def test_training_subjective_schema_error_stays_private_and_omits_manual_hint(
    client, subject_id, monkeypatch,
):
    secret = "SECRET_MODEL_ANSWER_9C21"
    with db_session() as session:
        kp = KnowledgePoint(subject_id=subject_id, name="递归", summary="函数直接或间接调用自身。")
        session.add(kp)
        session.flush()
        train = TrainingSession(
            subject_id=subject_id, mode="balanced", status="active", target_kp_ids_json=[kp.id],
        )
        session.add(train)
        session.flush()
        item = TrainingItem(
            session_id=train.id, ordinal=1, stage="variant", type="short", kp_id=kp.id,
            payload_json={
                "stem": "简述递归的两个必要条件。",
                "points": 5,
                "answer": {"model_answer": secret},
                "rubric": [{"point": "基准情形", "weight": 1}],
            },
        )
        session.add(item)
        session.flush()
        session_id, item_id = train.id, item.id

    class BrokenService:
        def generate(self, **kwargs):
            raise LLMOutputError(f"模型输出不符合约定格式：bad field input_value='{secret}'")

    monkeypatch.setattr(training, "llm_service", lambda: BrokenService())
    response = client.post(
        f"/api/training/sessions/{session_id}/items/{item_id}/answer",
        json={"response": {"text": "需要基准条件和递归推进。"}},
    )
    assert response.status_code == 502
    detail = response.json()["detail"]
    assert secret not in detail
    assert "手动给分" not in detail
    assert "模型输出格式异常" in detail


def test_material_attempt_and_answer_serializers_sanitize_errors_and_internal_keys(
    client, subject_id,
):
    secret = "PRIVATE_LEAK_TOKEN_4B18"
    diagnostic = f"模型输出不符合约定格式：input_value='{secret}'"
    with db_session() as session:
        mat = Material(
            subject_id=subject_id, title="错误过滤资料", source_type="paste",
            status="failed", error=diagnostic,
        )
        exam = Exam(
            subject_id=subject_id, title="错误过滤试卷", status="ready",
            question_count=1, total_points=5,
        )
        session.add_all([mat, exam])
        session.flush()
        q = Question(
            exam_id=exam.id, ordinal=1, type="short", stem="简述哈希冲突处理。",
            points=5, answer_json={"model_answer": "链地址法"},
        )
        attempt = ExamAttempt(
            exam_id=exam.id, status="grading_failed", grading_status="failed",
            max_score=5, grading_error=diagnostic,
        )
        session.add_all([q, attempt])
        session.flush()
        ans = Answer(
            attempt_id=attempt.id, question_id=q.id, response_json={"text": "拉链法"},
            score=0.0, is_correct=False, needs_review=True, grading_source="fallback",
            ai_feedback_json={
                "verdict": "待人工评分",
                "detail": f"AI 评分失败：{diagnostic}",
                "_mastery_applied": {"kp": {"ratio": 1.0, "sample": 1}},
                "_mastery_legacy_preserved": True,
            },
        )
        session.add(ans)
        session.flush()
        mat_id, attempt_id = mat.id, attempt.id

    mat_resp = client.get(f"/api/materials/{mat_id}")
    assert mat_resp.status_code == 200
    assert secret not in mat_resp.text

    att_resp = client.get(f"/api/attempts/{attempt_id}")
    assert att_resp.status_code == 200
    assert secret not in att_resp.text
    feedback = att_resp.json()["answers"][0]["feedback"]
    assert not any(k.startswith("_") for k in feedback)

    report_resp = client.get(f"/api/attempts/{attempt_id}/report")
    assert report_resp.status_code == 200
    assert secret not in report_resp.text
    report_feedback = report_resp.json()["questions"][0]["answer"]["feedback"]
    assert not any(k.startswith("_") for k in report_feedback)


def test_deepseek_provider_redacts_api_key_and_url_credentials_in_errors(monkeypatch):
    secret_key = "sk-live-secret-99887766"
    provider = DeepSeekProvider(
        api_key=secret_key,
        base_url="https://user:pass@relay.example.com/v1?api_key=querysecret",
        model="deepseek-chat",
        max_retries=1,
    )

    original_client = httpx.Client

    def echo_secret(request):
        if request.method == "POST":
            return httpx.Response(
                401,
                json={"error": {"message": f"Incorrect API key provided: {secret_key} at {request.url}"}},
            )
        raise httpx.ConnectError(f"failed connecting to {request.url} with Bearer {secret_key}")

    transport = httpx.MockTransport(echo_secret)
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: original_client(transport=transport, **kwargs))

    with pytest.raises(LLMError) as exc_complete:
        provider.complete(LLMRequest(purpose="t", system="s", user="u"))
    msg1 = str(exc_complete.value)
    assert secret_key not in msg1
    assert "pass@" not in msg1
    assert "querysecret" not in msg1

    with pytest.raises(LLMError) as exc_discover:
        provider.discover_model()
    msg2 = str(exc_discover.value)
    assert secret_key not in msg2
    assert "pass@" not in msg2
    assert "querysecret" not in msg2


def test_manual_grade_on_grading_failed_preserves_objective_mastery_and_allows_retry(
    client, subject_id,
):
    with db_session() as session:
        kp_obj = KnowledgePoint(subject_id=subject_id, name="线性表", summary="线性结构")
        kp_s1 = KnowledgePoint(subject_id=subject_id, name="二叉树", summary="树形结构")
        kp_s2 = KnowledgePoint(subject_id=subject_id, name="哈希表", summary="散列结构")
        session.add_all([kp_obj, kp_s1, kp_s2])
        session.flush()
        exam = Exam(
            subject_id=subject_id, title="失败恢复补分", status="ready",
            question_count=3, total_points=15,
        )
        session.add(exam)
        session.flush()
        q1 = Question(
            exam_id=exam.id, ordinal=1, type="single", stem="客观题", points=5,
            answer_json={"value": "A"}, kp_ids_json=[kp_obj.id],
        )
        q2 = Question(
            exam_id=exam.id, ordinal=2, type="short", stem="主观题1", points=5,
            answer_json={"model_answer": "要点1"}, kp_ids_json=[kp_s1.id],
        )
        q3 = Question(
            exam_id=exam.id, ordinal=3, type="short", stem="主观题2", points=5,
            answer_json={"model_answer": "要点2"}, kp_ids_json=[kp_s2.id],
        )
        attempt = ExamAttempt(
            exam_id=exam.id, status="grading_failed", grading_status="failed", max_score=15,
        )
        session.add_all([q1, q2, q3, attempt])
        session.flush()
        # Q1 auto-graded at submit time (no _mastery_applied yet); Q2 & Q3 never graded.
        session.add_all([
            Answer(
                attempt_id=attempt.id, question_id=q1.id, response_json={"value": "A"},
                score=5.0, is_correct=True, needs_review=False, grading_source="auto",
                ai_feedback_json={"verdict": "正确"},
            ),
            Answer(attempt_id=attempt.id, question_id=q2.id, response_json={"text": "答2"}),
            Answer(attempt_id=attempt.id, question_id=q3.id, response_json={"text": "答3"}),
        ])
        session.flush()
        attempt_id, q2_id, q3_id, kp_obj_id = attempt.id, q2.id, q3.id, kp_obj.id

    # Manual grade Q2 while Q3 is still ungraded -> keeps grading_failed AND records Q1 mastery.
    res1 = client.post(
        f"/api/attempts/{attempt_id}/answers/{q2_id}/grade",
        json={"score": 4, "feedback": "不错"},
    )
    assert res1.status_code == 200, res1.text
    assert res1.json()["status"] == "grading_failed"
    with db_session() as session:
        m_obj = session.scalar(select(Mastery).where(Mastery.kp_id == kp_obj_id))
        assert m_obj is not None and m_obj.attempts == 1 and m_obj.score == 100.0

    # Retrying submission is still allowed and completes Q3.
    res2 = client.post(f"/api/attempts/{attempt_id}/submit")
    assert res2.status_code == 200, res2.text
    assert res2.json()["status"] == "graded"
    with db_session() as session:
        ans3 = session.scalar(
            select(Answer).where(Answer.attempt_id == attempt_id, Answer.question_id == q3_id)
        )
        assert ans3 is not None and ans3.score is not None


def test_review_cards_not_exposed_before_diagnosis_commits_graded(subject_id, monkeypatch):
    with db_session() as session:
        exam = Exam(
            subject_id=subject_id, title="诊断中途失败", status="ready",
            question_count=1, total_points=5,
        )
        session.add(exam)
        session.flush()
        q = Question(
            exam_id=exam.id, ordinal=1, type="short", stem="简述栈的特点。", points=5,
            answer_json={"model_answer": "后进先出"},
        )
        attempt = ExamAttempt(exam_id=exam.id, status="submitted", max_score=5)
        session.add_all([q, attempt])
        session.flush()
        session.add(Answer(attempt_id=attempt.id, question_id=q.id, response_json={"text": "错误答案"}))
        session.flush()
        attempt_id, q_id = attempt.id, q.id

    def failing_diagnose(*args, **kwargs):
        raise RuntimeError("boom during diagnose")

    monkeypatch.setattr(grading, "_diagnose", failing_diagnose)
    with pytest.raises(RuntimeError):
        grading.run_grade_attempt(attempt_id)

    with db_session() as session:
        assert session.get(ExamAttempt, attempt_id).status == "grading_failed"
        assert session.scalar(select(ReviewCard).where(ReviewCard.question_id == q_id)) is None


def test_same_tick_queued_job_is_dispatched_and_preferred_over_failed(subject_id):
    ts = utcnow()
    with db_session() as session:
        old = Job(kind="ingest", ref_id="same-tick-ref", status="failed", error="old", created_at=ts)
        new = Job(kind="ingest", ref_id="same-tick-ref", status="queued", created_at=ts)
        session.add_all([old, new])
        session.flush()
        old_id, new_id = old.id, new.id

    runner = jobs.JobRunner(workers=0)
    latest = runner.latest_for("ingest", "same-tick-ref")
    assert latest is not None and latest.id == new_id

    dispatched: list[str] = []
    runner.dispatch = lambda jid, *, kind: dispatched.append(jid)  # type: ignore[method-assign]
    runner.dispatch_staged("ingest", "same-tick-ref")
    assert dispatched == [new_id]
    assert old_id != new_id


def test_long_xlsx_filename_preserves_xlsx_suffix_on_disk(client, subject_id):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "概念表"
    ws.append(["概念", "定义"])
    ws.append(["哈希表", "通过哈希函数将键映射到桶位置，平均查找复杂度 O(1)。"])
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()

    long_name = ("数据表" * 70) + ".xlsx"
    response = client.post(
        "/api/materials",
        data={"subject_id": subject_id},
        files={"files": (long_name, buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert response.status_code == 201, response.text
    mat = response.json()[0]
    assert mat["status"] == "ready"
    assert mat["filename"].endswith(".xlsx")


def test_partial_fill_never_rounds_up_to_full_marks_and_rejects_malformed_types():
    correct, score, _ = grading.grade_objective_parts(
        qtype="fill",
        points=1.0,
        answer={"blanks": [["a"], ["b"], ["c"], ["d"]]},
        response={"blanks": ["a", "b", "c", "wrong"]},
    )
    assert correct is False
    assert score < 1.0

    # Malformed non-list responses must not raise TypeError.
    c_mul, s_mul, _ = grading.grade_objective_parts(
        qtype="multiple", points=4, answer={"values": ["A", "B"]}, response={"values": 123},
    )
    assert c_mul is False and s_mul == 0.0
    c_fill, s_fill, _ = grading.grade_objective_parts(
        qtype="fill", points=4, answer={"blanks": [["A"]]}, response={"blanks": True},
    )
    assert c_fill is False and s_fill == 0.0


def test_parse_pptx_extracts_tables_and_grouped_shapes(tmp_path):
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    table_shape = slide.shapes.add_table(2, 2, Inches(1), Inches(1), Inches(4), Inches(1.5))
    table_shape.table.cell(0, 0).text = "算法"
    table_shape.table.cell(0, 1).text = "复杂度"
    table_shape.table.cell(1, 0).text = "归并排序"
    table_shape.table.cell(1, 1).text = "O(n log n)"

    group = slide.shapes.add_group_shape()
    tb = group.shapes.add_textbox(Inches(1), Inches(3), Inches(4), Inches(1))
    tb.text_frame.text = "分组内的重点提示"

    path = tmp_path / "slides.pptx"
    prs.save(str(path))

    doc = parse_pptx(path)
    full = "\n".join(block.text for block in doc.blocks)
    assert "归并排序 | O(n log n)" in full
    assert "分组内的重点提示" in full


def test_extract_json_skips_preamble_braces_and_reads_fenced_block():
    text = r'对于公式 $\frac{1}{2}$ 与集合 {a, b}，结果如下：```json' + '\n{"score": 4.5, "comment": "良好"}\n```'
    assert extract_json(text) == {"score": 4.5, "comment": "良好"}

    text2 = '前置说明 {不是合法json} 后面才是真正输出：{"ok": true}'
    assert extract_json(text2) == {"ok": True}


def test_empty_subjective_review_and_training_short_circuit_without_llm(subject_id, monkeypatch):
    def forbidden_llm():
        raise AssertionError("LLM must not be called for empty subjective answer")

    monkeypatch.setattr(review, "llm_service", forbidden_llm)
    monkeypatch.setattr(training, "llm_service", forbidden_llm)

    q = Question(
        exam_id="e", ordinal=1, type="short", stem="简述事务隔离级别。",
        points=5, answer_json={"model_answer": "读未提交/读已提交/可重复读/串行化"},
    )
    correct, score, fb, source = review._grade_response(q, {"text": "   "})
    assert correct is False and score == 0.0 and source == "auto" and fb["verdict"] == "未作答"


def test_offline_cleared_model_rediscovers_when_switching_online(client, monkeypatch):
    from app.models import AppSetting
    from app.routers import meta
    from app.services.settings_service import LLM_SETTINGS_KEY

    with db_session() as session:
        row = session.get(AppSetting, LLM_SETTINGS_KEY)
        previous = dict(row.value_json or {}) if row is not None else None
    monkeypatch.setattr(
        meta,
        "build_provider",
        lambda runtime: SimpleNamespace(
            name=runtime.provider,
            discover_model=lambda: "auto-found-model",
        ),
    )
    try:
        r1 = client.put("/api/settings", json={"provider": "mock", "model": ""})
        assert r1.status_code == 200
        r2 = client.put("/api/settings", json={"provider": "auto", "api_key": "sk-test-online-123"})
        assert r2.status_code == 200
        assert r2.json()["model"] == "auto-found-model"
    finally:
        with db_session() as session:
            row = session.get(AppSetting, LLM_SETTINGS_KEY)
            if previous is None:
                if row is not None:
                    session.delete(row)
            elif row is None:
                session.add(AppSetting(key=LLM_SETTINGS_KEY, value_json=previous))
            else:
                row.value_json = previous


def test_english_fallback_kps_and_mock_training_plan_do_not_produce_empty_items():
    fallback = ingest._fallback_knowledge_points(
        [{"heading": "第 1 页", "text": "Dijkstra shortest path algorithm uses a priority queue for weighted graphs."}],
        ["chunk-1"],
    )
    assert "第 1 页" not in fallback
    assert len(fallback) >= 1

    plan = MockProvider()._training_plan({
        "focus": [{"kp_name": "Dijkstra", "score": 30}],
        "chunks": [{"text": "Dijkstra shortest path algorithm works on non-negative weights."}],
        "mode": "drill_heavy",
        "item_count": 3,
    })
    assert len(plan["items"]) == 3
    assert any(item["stage"] != "explain" for item in plan["items"])


def test_duplicate_spec_types_generate_distinct_seeds_and_questions(client, subject_id):
    pasted = client.post(
        "/api/materials/paste",
        json={
            "subject_id": subject_id,
            "title": "数据结构讲义",
            "text": (
                "第一章 线性表：线性表是由相同类型元素构成的有限序列，顺序存储支持随机访问。"
                "第二章 栈与队列：栈是后进先出的线性表，队列是先进先出的线性表，循环队列可避免假溢出。"
                "第三章 二叉树：二叉搜索树左子树节点小于根节点，右子树节点大于根节点，查找复杂度对数级。"
                "第四章 哈希表：哈希函数将键映射到数组槽位，冲突可通过链地址法或开放定址法解决。"
            ),
        },
    )
    assert pasted.status_code == 201
    mat_id = pasted.json()["id"]
    created = client.post(
        "/api/exams",
        json={
            "subject_id": subject_id,
            "material_ids": [mat_id],
            "specs": [
                {"type": "single", "count": 1, "points": 2, "difficulty": 1},
                {"type": "single", "count": 1, "points": 3, "difficulty": 4},
            ],
        },
    )
    assert created.status_code == 201, created.text
    detail = client.get(f"/api/exams/{created.json()['id']}").json()
    assert detail["status"] == "ready"
    assert len(detail["questions"]) == 2
    assert detail["questions"][0]["stem"] != detail["questions"][1]["stem"]
