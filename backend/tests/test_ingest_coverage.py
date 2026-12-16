"""Imports must not silently discard text or cite chunks the model never saw."""

from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.db import db_session
from app.models import ChunkKP
from app.parsers.common import ParsedBlock
from app.services import ingest
from app.services.llm.contracts import KPExtraction, KPItem


def _extract(monkeypatch, chunks, generate):
    monkeypatch.setattr(ingest, "llm_service", lambda: SimpleNamespace(generate=generate))
    return ingest._extract_knowledge_points(
        chunks=chunks,
        chunk_ids=[f"chunk-{index}" for index in range(len(chunks))],
        report=lambda *_: None,
    ).details


def test_small_sections_do_not_merge_into_an_unbounded_chunk():
    blocks = [ParsedBlock(text=f"section-{index}:" + "内容" * 30, heading=f"标题-{index}") for index in range(80)]
    chunks = ingest.build_chunks(blocks, target=300)
    assert all(len(chunk["text"]) <= 360 for chunk in chunks)
    assert "\n".join(chunk["text"] for chunk in chunks) == "\n".join(block.text for block in blocks)


@pytest.mark.parametrize("section_count", [160, 161, 321])
def test_long_material_keeps_every_section_in_source_order(section_count):
    blocks = [
        ParsedBlock(text=f"section-{index}:" + "内容" * 100, heading=f"标题-{index}")
        for index in range(section_count)
    ]
    chunks = ingest.build_chunks(blocks, target=300)
    assert len(chunks) == section_count
    assert [chunk["text"] for chunk in chunks] == [block.text for block in blocks]
    assert [chunk["heading"] for chunk in chunks] == [block.heading for block in blocks]
    assert chunks[-1]["text"] == blocks[-1].text


def test_extraction_reaches_sections_after_the_eighth_batch(monkeypatch):
    chunks = [{"heading": f"章节-{index}", "text": f"资料-{index}"} for index in range(95)]
    seen = []

    def generate(**kwargs):
        indices = [chunk["index"] for chunk in kwargs["mock_context"]["chunks"]]
        seen.extend(indices)
        return KPExtraction(knowledge_points=[KPItem(name="完整资料", chunk_indices=indices)])

    details = _extract(monkeypatch, chunks, generate)
    assert seen == list(range(95))
    assert {pair[0] for pair in details[0]["chunk_kp_pairs"]} == {f"chunk-{index}" for index in seen}


def test_prompt_budget_splits_batches_without_hiding_mock_sources(monkeypatch):
    chunks = [{"heading": f"章节-{index}", "text": str(index) * 4000} for index in range(5)]
    seen = []

    def generate(**kwargs):
        visible = kwargs["mock_context"]["chunks"]
        expected = "\n\n".join(f"[{chunk['index']}]（{chunk['heading']}）\n{chunk['text']}" for chunk in visible)
        assert kwargs["chunks"] == expected
        assert len(expected) <= 9000
        indices = [chunk["index"] for chunk in visible]
        seen.extend(indices)
        return KPExtraction(knowledge_points=[KPItem(name="有据知识点", chunk_indices=indices)])

    details = _extract(monkeypatch, chunks, generate)
    assert seen == list(range(5))
    assert len(details[0]["chunk_kp_pairs"]) == 5


def test_extraction_rejects_citations_outside_the_current_batch(monkeypatch):
    chunks = [{"heading": "章节", "text": "原始资料"} for _ in range(11)]

    def generate(**kwargs):
        index = kwargs["mock_context"]["chunks"][0]["index"]
        items = [KPItem(name=f"已见知识点-{index}", chunk_indices=[0, index, 999])]
        if index == 10:
            items.append(KPItem(name="未见知识点", chunk_indices=[0, 999]))
        return KPExtraction(knowledge_points=items)

    details = {item["name"]: item for item in _extract(monkeypatch, chunks, generate)}
    assert details["已见知识点-10"]["chunk_kp_pairs"] == [("chunk-10", 1.0)]
    assert "未见知识点" not in details


def test_long_import_extracts_and_links_the_last_batch_without_truncation(
    client, subject_id, monkeypatch,
):
    section_count = 171
    sections = [f"第{index}段的资料内容。" * 30 for index in range(section_count)]
    text = "\n".join(f"# 章节-{index}\n{section}" for index, section in enumerate(sections))
    batches = []

    def generate(**kwargs):
        visible = kwargs["mock_context"]["chunks"]
        indices = [chunk["index"] for chunk in visible]
        assert len(indices) <= 10
        assert len(kwargs["chunks"]) <= 9000
        assert [chunk["text"] for chunk in visible] == [sections[index] for index in indices]
        batches.append(indices)
        return KPExtraction(knowledge_points=[KPItem(name="长资料完整覆盖回归", chunk_indices=indices)])

    monkeypatch.setattr(ingest, "llm_service", lambda: SimpleNamespace(generate=generate))
    response = client.post(
        "/api/materials/paste", json={"subject_id": subject_id, "title": "超长资料", "text": text}
    )
    assert response.status_code == 201, response.text
    material_id = response.json()["id"]
    try:
        detail = client.get(f"/api/materials/{material_id}").json()
        assert detail["status"] == "ready", detail["error"]
        assert detail["error"] == ""
        assert detail["chunk_count"] == len(detail["chunks"]) == section_count
        assert [chunk["ordinal"] for chunk in detail["chunks"]] == list(range(section_count))
        assert [chunk["text"] for chunk in detail["chunks"]] == sections
        assert [index for batch in batches for index in batch] == list(range(section_count))
        assert batches[-1] == [170]
        assert len(detail["knowledge_points"]) == 1
        kp_id = detail["knowledge_points"][0]["id"]
        assert all(chunk["kp_ids"] == [kp_id] for chunk in detail["chunks"])
        assert detail["extraction_report"] == {
            "status": "complete", "total_chunks": section_count, "total_batches": 18,
            "successful_batches": 18, "failed_batches": [],
            "ai_processed_chunks": section_count, "fallback_processed_chunks": 0,
            "linked_chunks": section_count, "knowledge_point_count": 1,
            "omitted_knowledge_point_count": 0,
        }
        assert detail["job"]["status"] == "succeeded"

        old_chunk_ids = {chunk["id"] for chunk in detail["chunks"]}
        batches.clear()
        reparsed = client.post(f"/api/materials/{material_id}/reparse")
        assert reparsed.status_code == 200, reparsed.text
        refreshed = client.get(f"/api/materials/{material_id}").json()
        assert refreshed["status"] == "ready", refreshed["error"]
        assert refreshed["job"]["status"] == "succeeded"
        assert refreshed["extraction_report"] == detail["extraction_report"]
        assert refreshed["chunk_count"] == len(refreshed["chunks"]) == section_count
        assert [chunk["ordinal"] for chunk in refreshed["chunks"]] == list(range(section_count))
        assert [chunk["text"] for chunk in refreshed["chunks"]] == sections
        assert not old_chunk_ids.intersection(chunk["id"] for chunk in refreshed["chunks"])
        assert all(chunk["kp_ids"] == [kp_id] for chunk in refreshed["chunks"])
        assert [index for batch in batches for index in batch] == list(range(section_count))
        assert batches[-1] == [170]

        with db_session() as session:
            assert list(session.scalars(select(ChunkKP).where(ChunkKP.chunk_id.in_(old_chunk_ids)))) == []
    finally:
        client.delete(f"/api/materials/{material_id}")


def test_import_does_not_repeat_text_before_an_exact_multiple_long_sentence(client, subject_id):
    # This crosses both parser normalisation (2400) and ingestion (700) seams.
    text = "前一句。" + "长" * 4799 + "。结束句。"
    response = client.post("/api/materials/paste", json={
        "subject_id": subject_id, "title": "长句原文完整性", "text": text,
    })
    assert response.status_code == 201, response.text
    material_id = response.json()["id"]
    try:
        detail = client.get(f"/api/materials/{material_id}").json()
        assert detail["status"] == "ready", detail["error"]
        original = "".join(chunk["text"].replace("\n", "") for chunk in detail["chunks"])
        assert original == text
        assert original.count("前一句。") == 1
    finally:
        client.delete(f"/api/materials/{material_id}")
