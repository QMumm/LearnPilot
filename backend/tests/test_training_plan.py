"""A malformed model plan must repair or fail retryably, never become stuck active."""

import json

import pytest
from sqlalchemy import select

from app.db import db_session
from app.models import ChunkKP, KnowledgePoint, Mastery, Material, MaterialChunk, Subject, TrainingItem
from app.services.llm import service as llm_service
from app.services.llm.base import LLMResult


EXPLAIN = {"stage": "explain", "type": "short", "content": {"concept": "栈遵循后进先出。"}}
QUIZ = {"stage": "variant", "type": "truefalse", "stem": "栈遵循后进先出。", "answer": {"value": True}}


class PlanProvider:
    name = "mock"
    model = "training-plan-regression"

    def __init__(self, plans):
        self.plans = list(plans)
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        if request.purpose == "training_plan":
            payload = self.plans.pop(0) if len(self.plans) > 1 else self.plans[0]
        else:
            assert request.purpose == "training_summary"
            payload = {"verdict": "达标", "mastered": ["栈"], "next_steps": []}
        return LLMResult(text=json.dumps(payload, ensure_ascii=False), provider=self.name, model=self.model)


@pytest.fixture
def training_source(client):
    with db_session() as session:
        subject = Subject(name="训练计划完整性")
        session.add(subject)
        session.flush()
        kp = KnowledgePoint(subject_id=subject.id, name="栈", summary="栈遵循后进先出。")
        material = Material(subject_id=subject.id, title="栈资料", status="ready")
        session.add_all([kp, material])
        session.flush()
        chunk = MaterialChunk(material_id=material.id, ordinal=0, text="栈遵循后进先出。")
        session.add(chunk)
        session.flush()
        session.add(ChunkKP(chunk_id=chunk.id, kp_id=kp.id))
        ids = subject.id, kp.id
    yield ids
    with db_session() as session:
        session.delete(session.get(Subject, ids[0]))


def _create(client, source):
    subject_id, kp_id = source
    response = client.post("/api/training/sessions", json={
        "subject_id": subject_id, "kp_ids": [kp_id], "item_count": 2,
    })
    assert response.status_code == 201, response.text
    return response.json()


def _finish(client, train):
    for item in train["items"]:
        response = {"read": True} if item["stage"] == "explain" else {"value": True}
        result = client.post(f"/api/training/sessions/{train['id']}/items/{item['id']}/answer", json={"response": response})
        assert result.status_code == 200, result.text
    assert result.json()["status"] == "completed"
    assert result.json()["summary"]["verdict"] == "达标"


def test_explanation_only_plan_is_repaired_and_can_complete(client, training_source, monkeypatch):
    provider = PlanProvider([{"items": [EXPLAIN]}, {"items": [EXPLAIN, QUIZ]}])
    monkeypatch.setattr(llm_service, "build_provider", lambda _: provider)
    train = _create(client, training_source)
    assert train["status"] == "active"
    assert len(provider.requests) == 2
    assert "至少一道" in provider.requests[1].user
    _finish(client, train)
    with db_session() as session:
        mastery = session.scalar(select(Mastery).where(Mastery.kp_id == training_source[1]))
        assert mastery.attempts == 1


@pytest.mark.parametrize("invalid_items", [[], [EXPLAIN], [EXPLAIN] * 4 + [QUIZ]],
                         ids=["empty", "explanation-only", "practice-beyond-retained-limit"])
def test_unrepairable_plan_fails_without_items_and_can_retry(client, training_source, monkeypatch, invalid_items):
    provider = PlanProvider([{"items": invalid_items}])
    monkeypatch.setattr(llm_service, "build_provider", lambda _: provider)
    train = _create(client, training_source)
    assert train["status"] == "failed"
    assert train["error"]
    with db_session() as session:
        assert session.scalar(select(TrainingItem).where(TrainingItem.session_id == train["id"])) is None
        assert session.scalar(select(Mastery).where(Mastery.kp_id == training_source[1])) is None
    job = client.get("/api/jobs/latest", params={"kind": "training_plan", "ref_id": train["id"]}).json()
    assert job["status"] == "failed"

    provider.plans = [{"items": [EXPLAIN, QUIZ]}]
    retried = client.post(f"/api/jobs/{job['id']}/retry")
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "succeeded"
    recovered = client.get(f"/api/training/sessions/{train['id']}").json()
    assert recovered["status"] == "active"
    _finish(client, recovered)
