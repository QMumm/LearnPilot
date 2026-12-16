from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.db import db_session
from app.models import Exam, GenerationRequest, Job, KnowledgePoint, TrainingSession
from app.services import jobs


@pytest.mark.parametrize("path,model,fields,change", [
    ("/api/exams", Exam, {"specs": [{"type": "single"}]}, {"title": "修改标题"}),
    ("/api/training/sessions", TrainingSession, {}, {"item_count": 7}),
])
def test_generation_request_one_resource_under_concurrency_and_after_removal(client, monkeypatch, path, model, fields, change):
    sid = client.post("/api/subjects", json={"name": uuid4().hex}).json()["id"]
    with db_session() as session:
        session.add(KnowledgePoint(subject_id=sid, name="复习目标"))
    monkeypatch.setattr(jobs.runner, "dispatch_staged", lambda *_: None)
    payload = dict(subject_id=sid, request_id=uuid4().hex, **fields)
    try:
        with ThreadPoolExecutor(4) as pool:
            responses = list(pool.map(lambda _: client.post(path, json=payload), range(4)))
        assert all(response.status_code == 201 for response in responses)
        resources = {r.json()["id"] for r in responses}
        assert len(resources) == 1
        resource_id = resources.pop()
        with db_session() as session:
            assert session.scalars(select(model.id).where(model.subject_id == sid)).all() == [resource_id]
            job = session.scalars(select(Job).where(Job.ref_id == resource_id)).one()
            job.status = "failed"
            session.get(model, resource_id).status = "failed"
        replay = client.post(path, json=payload)
        assert replay.json()["id"] == resource_id and replay.json()["status"] == "failed"
        assert client.post(path, json={**payload, **change}).status_code == 409
        assert client.delete(path + "/" + resource_id).status_code == 204
        assert client.post(path, json=payload).status_code == 409
        replacement = client.post(path, json={**payload, "request_id": uuid4().hex})
        assert replacement.status_code == 201 and replacement.json()["id"] != resource_id
    finally:
        assert client.delete("/api/subjects/" + sid).status_code == 204
    with db_session() as session:
        assert not session.scalar(select(GenerationRequest).where(GenerationRequest.subject_id == sid))


def test_failed_validation_does_not_consume_generation_identity(client, monkeypatch):
    sid = client.post("/api/subjects", json={"name": uuid4().hex}).json()["id"]
    monkeypatch.setattr(jobs.runner, "dispatch_staged", lambda *_: None)
    payload = dict(subject_id=sid, request_id=uuid4().hex, specs=[{"type": "single"}])
    try:
        assert client.post("/api/exams", json={**payload, "material_ids": ["missing"]}).status_code == 400
        assert client.post("/api/exams", json=payload).status_code == 201
    finally:
        assert client.delete("/api/subjects/" + sid).status_code == 204
