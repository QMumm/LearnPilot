"""Reparsing replaces source associations and reports without erasing learning."""

from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.db import db_session
from app.models import ChunkKP, KnowledgePoint, Mastery, Material, MaterialChunk
from app.services import ingest
from app.services.llm.base import LLMError
from app.services.llm.contracts import KPExtraction, KPItem


@pytest.fixture
def source_subject(client):
    response = client.post("/api/subjects", json={"name": "资料恢复回归"})
    assert response.status_code == 201, response.text
    subject_id = response.json()["id"]
    yield subject_id
    assert client.delete(f"/api/subjects/{subject_id}").status_code == 204


def test_reparse_replaces_partial_report_and_links_but_preserves_knowledge_identity(
    client, source_subject, monkeypatch,
):
    fail_second_batch = True

    def generate(**kwargs):
        indices = [chunk["index"] for chunk in kwargs["mock_context"]["chunks"]]
        if fail_second_batch and indices[0] >= 10:
            raise LLMError("测试中的批次失败")
        return KPExtraction(knowledge_points=[KPItem(
            name="共享知识点", summary="重新解析应复用这一知识点。", chunk_indices=indices,
        )])

    monkeypatch.setattr(ingest, "llm_service", lambda: SimpleNamespace(generate=generate))
    # Each heading-aware section is one full chunk, so twelve sections make two batches.
    text = "\n".join(
        f"# 共享知识点\n第{index}段内容：" + "恢复资料原文。" * 100
        for index in range(12)
    )
    response = client.post("/api/materials/paste", json={
        "subject_id": source_subject, "title": "部分结果重解析", "text": text,
    })
    assert response.status_code == 201, response.text
    material_id = response.json()["id"]
    first = client.get(f"/api/materials/{material_id}").json()
    assert first["status"] == "ready"
    assert first["chunk_count"] == 12
    assert first["extraction_report"]["status"] == "partial"
    assert first["extraction_report"]["failed_batches"] == [2]
    old_chunk_ids = {chunk["id"] for chunk in first["chunks"]}
    shared_id = next(kp["id"] for kp in first["knowledge_points"] if kp["name"] == "共享知识点")
    with db_session() as session:
        session.add(Mastery(subject_id=source_subject, kp_id=shared_id, attempts=3,
                            correct=2, score=67, trend_json=[55, 67]))

    fail_second_batch = False
    reparsed = client.post(f"/api/materials/{material_id}/reparse")
    assert reparsed.status_code == 200, reparsed.text
    final = client.get(f"/api/materials/{material_id}").json()
    assert final["status"] == "ready"
    assert final["extraction_report"] == {
        "status": "complete", "total_chunks": 12, "total_batches": 2,
        "successful_batches": 2, "failed_batches": [], "ai_processed_chunks": 12,
        "fallback_processed_chunks": 0, "linked_chunks": 12,
        "knowledge_point_count": 1, "omitted_knowledge_point_count": 0,
    }
    assert final["kp_count"] == 1
    assert [kp["id"] for kp in final["knowledge_points"]] == [shared_id]
    new_chunk_ids = {chunk["id"] for chunk in final["chunks"]}
    assert len(new_chunk_ids) == 12 and not old_chunk_ids.intersection(new_chunk_ids)
    assert all(chunk["kp_ids"] == [shared_id] for chunk in final["chunks"])
    # A fresh request must read the durable report, rather than a one-off task message.
    assert client.get(f"/api/materials/{material_id}").json()["extraction_report"] == final["extraction_report"]
    with db_session() as session:
        assert list(session.scalars(select(ChunkKP).where(ChunkKP.chunk_id.in_(old_chunk_ids)))) == []
        links = session.execute(select(ChunkKP.chunk_id, ChunkKP.kp_id).where(ChunkKP.chunk_id.in_(new_chunk_ids))).all()
        assert len(links) == len(set(links)) == 12
        assert {kp.id for kp in session.scalars(select(KnowledgePoint).where(
            KnowledgePoint.subject_id == source_subject, KnowledgePoint.name == "共享知识点",
        ))} == {shared_id}
        mastery = session.scalar(select(Mastery).where(Mastery.kp_id == shared_id))
        assert (mastery.attempts, mastery.correct, mastery.score, mastery.trend_json) == (3, 2, 67, [55, 67])


def test_material_detail_returns_all_supported_160_chunks(client, source_subject):
    with db_session() as session:
        material = Material(subject_id=source_subject, title="完整原文范围", status="ready", chunk_count=160)
        kp = KnowledgePoint(subject_id=source_subject, name="末段知识点")
        session.add_all([material, kp])
        session.flush()
        material_id, kp_id = material.id, kp.id
        chunks = [MaterialChunk(material_id=material_id, ordinal=index, text=f"完整原文第{index + 1}段")
                  for index in range(160)]
        session.add_all(chunks)
        session.flush()
        last_id = chunks[-1].id
        session.add(ChunkKP(chunk_id=last_id, kp_id=kp_id))
    response = client.get(f"/api/materials/{material_id}")
    assert response.status_code == 200, response.text
    detail = response.json()
    assert detail["chunk_count"] == len(detail["chunks"]) == 160
    assert [chunk["ordinal"] for chunk in detail["chunks"]] == list(range(160))
    assert detail["chunks"][-1]["id"] == last_id
    assert detail["chunks"][-1]["text"] == "完整原文第160段"
    assert detail["chunks"][-1]["kp_ids"] == [kp_id]
    assert detail["knowledge_points"][0]["id"] == kp_id
