"""Malformed model answers must not escape through public generation errors."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from app.db import db_session
from app.models import AiCall, ChunkKP, Exam, ExamAttempt, Job, KnowledgePoint, Material, MaterialChunk, Subject, TrainingSession
from app.services import exam_gen, jobs
from app.services.llm import service as llm_module
from app.services.llm.base import LLMResult
from app.services.settings_service import RuntimeLLMSettings


REFERENCE_ANSWER = "PRIVATE_REFERENCE_ANSWER_7F19"
SOURCE = "队列是一种先进先出的线性表，入队发生在队尾，出队发生在队头。"


class MalformedAnswerProvider:
    name = "controlled-memory-provider"
    model = "privacy-fixture"

    def __init__(self, phase: str):
        self.phase = phase
        self.model = f"privacy-fixture-{phase}"
        self.generation_calls = 0
        self.review_calls = 0

    def complete(self, request):
        if request.purpose == "review_exam":
            self.review_calls += 1
            payload = {"checked_question_indices": [0], "issues": [{
                "question_index": 0, "kind": "rubric_scope", "reason": "评分要求应与题干一致。",
            }]}
        else:
            self.generation_calls += 1
            question = {
                "type": "fill", "stem": "队列遵循＿＿＿＿的原则。",
                "answer": {"blanks": [["先进先出"]]}, "explanation": "根据资料中的定义。",
                "kp_names": ["队列"], "source_indices": [0], "source_quote": SOURCE,
            }
            if self.phase == "initial" or self.generation_calls > 1:
                # Real schema validation includes this malformed answer value
                # in its diagnostic; no preconstructed LLMError is injected.
                question["answer"] = REFERENCE_ANSWER
            payload = {"questions": [question]}
        return LLMResult(text=json.dumps(payload, ensure_ascii=False), provider=self.name, model=self.model)


@pytest.fixture
def private_exam_source(client):
    with db_session() as session:
        subject = Subject(name="生成错误答案保护")
        session.add(subject)
        session.flush()
        material = Material(subject_id=subject.id, title="队列讲义", status="ready")
        kp = KnowledgePoint(subject_id=subject.id, name="队列", summary=SOURCE)
        session.add_all([material, kp])
        session.flush()
        chunk = MaterialChunk(material_id=material.id, ordinal=0, text=SOURCE)
        session.add(chunk)
        session.flush()
        session.add(ChunkKP(chunk_id=chunk.id, kp_id=kp.id))
        source = subject.id, material.id, kp.id
    try:
        yield source
    finally:
        assert client.delete(f"/api/subjects/{source[0]}").status_code == 204


@pytest.mark.parametrize("phase", ["initial", "revision"])
def test_malformed_model_answers_stay_private_across_exam_job_and_retry_routes(
    client, private_exam_source, monkeypatch, phase,
):
    provider = MalformedAnswerProvider(phase)
    monkeypatch.setattr(llm_module, "build_provider", lambda _runtime: provider)
    runtime = RuntimeLLMSettings(
        requested_provider="deepseek", provider="deepseek", model=provider.model,
        base_url="http://memory-provider.invalid/v1", api_key="synthetic-key",
        temperature=0, source="privacy-test",
    )
    service = llm_module.LLMService(runtime)
    monkeypatch.setattr(exam_gen, "llm_service", lambda: service)
    subject_id, material_id, kp_id = private_exam_source
    created = client.post("/api/exams", json={
        "subject_id": subject_id, "material_ids": [material_id], "kp_ids": [kp_id],
        "specs": [{"type": "fill", "count": 1, "points": 5}],
    })
    assert created.status_code == 201
    exam = created.json()
    assert exam["status"] == "failed"
    latest = client.get("/api/jobs/latest", params={"kind": "create_exam", "ref_id": exam["id"]})
    assert latest.status_code == 200
    job = latest.json()
    assert job["status"] == "failed"
    assert provider.review_calls == (1 if phase == "revision" else 0)
    assert provider.generation_calls == (3 if phase == "revision" else 2)
    detail = client.get(f"/api/exams/{exam['id']}")
    assert detail.json()["questions"] == []
    surfaces = {
        "create-exam": created.text,
        "exam-detail": detail.text,
        "exam-list": client.get("/api/exams", params={"subject_id": subject_id}).text,
        "latest-job": latest.text,
        "job-detail": client.get(f"/api/jobs/{job['id']}").text,
        "job-events": client.get(f"/api/jobs/{job['id']}/events").text,
    }
    retried = client.post(f"/api/jobs/{job['id']}/retry")
    assert retried.status_code == 200
    assert retried.json()["status"] == "failed"
    surfaces["retry-job"] = retried.text

    # Diagnostic detail remains available internally even though exam/job API
    # messages should be safe to show before the learner submits an attempt.
    with db_session() as session:
        diagnostics = list(session.scalars(select(AiCall.error).where(AiCall.model == provider.model)))
    assert any(REFERENCE_ANSWER in error for error in diagnostics)
    leaked = [surface for surface, body in surfaces.items() if REFERENCE_ANSWER in body]
    assert leaked == [], f"Reference answer leaked through public routes: {leaked}"


@pytest.mark.parametrize("recovered", [False, True], ids=["existing-failure", "recovered-failure"])
@pytest.mark.parametrize("prefix", ["模型输出不符合约定格式：", "模型输出不符合约定格式:"], ids=["native-prefix", "ascii-colon-prefix"])
def test_legacy_validation_diagnostics_stay_private_without_rewriting_history(
    client, private_exam_source, recovered, prefix,
):
    subject_id, _material_id, _kp_id = private_exam_source
    diagnostic = f"{prefix}1 validation error for GeneratedExam; answer input_value='{REFERENCE_ANSWER}'"
    with db_session() as session:
        exam = Exam(
            subject_id=subject_id, title="历史生成失败试卷",
            status="generating" if recovered else "failed", error="" if recovered else diagnostic,
        )
        session.add(exam)
        session.flush()
        job = Job(kind="create_exam", ref_id=exam.id, status="failed", error=diagnostic)
        session.add(job)
        session.flush()
        exam_id, job_id = exam.id, job.id
    if recovered:
        jobs.JobRunner(workers=0)._reconcile_resources()

    surfaces = {
        "exam-detail": client.get(f"/api/exams/{exam_id}"),
        "exam-list": client.get("/api/exams", params={"subject_id": subject_id}),
        "dashboard": client.get("/api/stats/overview"),
        "latest-job": client.get("/api/jobs/latest", params={"kind": "create_exam", "ref_id": exam_id}),
        "job-detail": client.get(f"/api/jobs/{job_id}"),
        "job-events": client.get(f"/api/jobs/{job_id}/events"),
    }
    assert all(response.status_code == 200 for response in surfaces.values())
    assert surfaces["exam-detail"].json()["status"] == "failed"
    # Reading and recovery must preserve the original internal diagnostic.
    with db_session() as session:
        assert session.get(Exam, exam_id).error == diagnostic
        assert session.get(Job, job_id).error == diagnostic
    leaked = [surface for surface, response in surfaces.items() if REFERENCE_ANSWER in response.text]
    assert leaked == [], f"Legacy diagnostic leaked through public routes: {leaked}"


@pytest.mark.parametrize("message", [
    "API Key 无效或无权限：请检查渠道配置",
    "渠道账户余额不足，请检查服务商或中转站的账户余额。",
    "模型调用失败（HTTP 429）：quota exceeded",
    "网络错误：无法连接模型服务",
    "填空题合格题量不足配额：要求 2 题，实际 1 题；请补充资料或重试",
    "整卷质量检查输入过长，请减少题量或缩短题面与答案后重试；未截断任何题目",
    "该学习空间还没有知识点，请先导入资料并等待解析完成",
    "模型调用失败（HTTP 400）：模型输出不符合约定格式：provider-specific detail",
])
def test_public_error_filter_preserves_other_readable_diagnostics(client, private_exam_source, message):
    subject_id, _material_id, _kp_id = private_exam_source
    with db_session() as session:
        exam = Exam(subject_id=subject_id, title="可读错误", status="failed", error=message)
        session.add(exam)
        session.flush()
        job = Job(kind="create_exam", ref_id=exam.id, status="failed", error=message)
        session.add(job)
        session.flush()
        exam_id, job_id = exam.id, job.id

    assert client.get(f"/api/exams/{exam_id}").json()["error"] == message
    assert client.get(f"/api/jobs/{job_id}").json()["error"] == message


def test_legacy_diagnostics_are_filtered_in_embedded_exam_and_material_job_payloads(client, private_exam_source):
    subject_id, material_id, _kp_id = private_exam_source
    diagnostic = f"模型输出不符合约定格式：answer input_value='{REFERENCE_ANSWER}'"
    with db_session() as session:
        exam = Exam(subject_id=subject_id, title="历史错误嵌套输出", status="ready", error=diagnostic)
        session.add(exam)
        session.flush()
        attempt = ExamAttempt(exam_id=exam.id, status="graded", grading_status="done")
        session.add(attempt)
        session.add(Job(kind="ingest", ref_id=material_id, status="failed", error=diagnostic))
        session.flush()
        exam_id, attempt_id = exam.id, attempt.id
    responses = [
        client.get(f"/api/attempts/{attempt_id}"),
        client.get(f"/api/attempts/{attempt_id}/report"),
        client.get(f"/api/exams/{exam_id}/review"),
        client.get(f"/api/materials/{material_id}"),
    ]
    assert all(response.status_code == 200 for response in responses)
    assert all(REFERENCE_ANSWER not in response.text for response in responses)
    with db_session() as session:
        assert session.get(Exam, exam_id).error == diagnostic


def test_training_validation_errors_stay_private_across_creation_list_detail_and_retry(
    client, private_exam_source, monkeypatch,
):
    from types import SimpleNamespace

    provider = SimpleNamespace(
        name="training-privacy-provider", model="training-privacy-fixture",
        complete=lambda request: LLMResult(
            text=json.dumps({"items": [{
                "stage": "variant", "type": "short", "kp_name": "队列",
                "stem": "说明队列的访问顺序。", "answer": REFERENCE_ANSWER,
            }]}), provider="training-privacy-provider", model="training-privacy-fixture",
        ),
    )
    monkeypatch.setattr(llm_module, "build_provider", lambda _runtime: provider)
    subject_id, _material_id, kp_id = private_exam_source
    created = client.post("/api/training/sessions", json={
        "subject_id": subject_id, "kp_ids": [kp_id], "item_count": 3,
    })
    assert created.status_code == 201, created.text
    train = created.json()
    assert train["status"] == "failed"
    job_id = train["job"]["id"]
    surfaces = {
        "training-create": created,
        "training-detail": client.get(f"/api/training/sessions/{train['id']}"),
        "training-list": client.get("/api/training/sessions", params={"subject_id": subject_id}),
        "training-retry": client.post(f"/api/jobs/{job_id}/retry"),
        "training-after-retry": client.get(f"/api/training/sessions/{train['id']}"),
    }
    assert all(response.status_code in {200, 201} for response in surfaces.values())
    with db_session() as session:
        # Keep full diagnostics for debugging; only public messages are filtered.
        assert REFERENCE_ANSWER in session.get(TrainingSession, train["id"]).error
        diagnostics = list(session.scalars(select(AiCall.error).where(AiCall.model == provider.model)))
        assert any(REFERENCE_ANSWER in error for error in diagnostics)
    leaked = [surface for surface, response in surfaces.items() if REFERENCE_ANSWER in response.text]
    assert leaked == [], f"Training reference answer leaked through public routes: {leaked}"
