"""Extraction reports distinguish model processing, fallback and retained links."""

from types import SimpleNamespace

from app.services import ingest
from app.services.llm import LLMError
from app.services.llm.contracts import KPExtraction, KPItem


def _run(monkeypatch, count, generate):
    chunks = [{"heading": f"章节-{index:03d}", "text": f"第{index}章的独立原文。"} for index in range(count)]
    monkeypatch.setattr(ingest, "llm_service", lambda: SimpleNamespace(generate=generate))
    return ingest._extract_knowledge_points(
        chunks=chunks, chunk_ids=[f"c{index}" for index in range(count)], report=lambda *_: None,
    )


def test_partial_extraction_falls_back_only_for_the_failed_batch(monkeypatch):
    def generate(**kwargs):
        indices = [chunk["index"] for chunk in kwargs["mock_context"]["chunks"]]
        if indices[0] == 10:
            raise LLMError("synthetic-key-must-not-appear-in-report")
        return KPExtraction(knowledge_points=[KPItem(name="模型知识点", chunk_indices=indices)])

    result = _run(monkeypatch, 25, generate)
    assert result.report.model_dump() == {
        "status": "partial", "total_chunks": 25, "total_batches": 3,
        "successful_batches": 2, "failed_batches": [2], "ai_processed_chunks": 15,
        "fallback_processed_chunks": 10, "linked_chunks": 25,
        "knowledge_point_count": 11, "omitted_knowledge_point_count": 0,
    }
    links = {item["name"]: {pair[0] for pair in item["chunk_kp_pairs"]} for item in result.details}
    assert links["模型知识点"] == {f"c{index}" for index in list(range(10)) + list(range(20, 25))}
    for index in range(10, 20):
        assert links[f"章节-{index:03d}"] == {f"c{index}"}
    assert "synthetic-key" not in result.report.model_dump_json()


def test_all_failed_batches_scan_the_entire_document_and_report_the_limit(monkeypatch):
    def generate(**_):
        raise LLMError("offline fixture")

    # Same concept in every heading isolates scan coverage from the 40-KP limit.
    chunks = [{"heading": "共同知识点", "text": f"distinct {index}"} for index in range(95)]
    monkeypatch.setattr(ingest, "llm_service", lambda: SimpleNamespace(generate=generate))
    result = ingest._extract_knowledge_points(
        chunks=chunks, chunk_ids=[f"c{index}" for index in range(95)], report=lambda *_: None,
    )
    assert result.report.status == "fallback"
    assert result.report.successful_batches == 0
    assert result.report.failed_batches == list(range(1, 11))
    assert result.report.ai_processed_chunks == 0
    assert result.report.fallback_processed_chunks == 95
    assert result.report.linked_chunks == 95
    assert {pair[0] for pair in result.details[0]["chunk_kp_pairs"]} == {f"c{index}" for index in range(95)}

    limited = _run(monkeypatch, 45, generate)
    assert limited.report.status == "fallback"
    assert limited.report.fallback_processed_chunks == 45
    assert limited.report.knowledge_point_count == 40
    assert limited.report.omitted_knowledge_point_count == 5
    assert limited.report.linked_chunks == 40


def test_empty_or_uncited_model_output_uses_local_fallback(monkeypatch):
    for output in (KPExtraction(), KPExtraction(knowledge_points=[KPItem(name="无效引用", chunk_indices=[99])])):
        result = _run(monkeypatch, 2, lambda **_: output)
        assert result.report.status == "fallback"
        assert result.report.failed_batches == [1]
        assert result.report.linked_chunks == 2
        assert {item["name"] for item in result.details} == {"章节-000", "章节-001"}


def test_successful_batches_do_not_imply_all_chunks_have_a_knowledge_point(monkeypatch):
    result = _run(monkeypatch, 25, lambda **kwargs: KPExtraction(knowledge_points=[
        KPItem(name="合并概念", chunk_indices=[kwargs["mock_context"]["chunks"][0]["index"]])
    ]))
    assert result.report.status == "complete"
    assert result.report.failed_batches == []
    assert result.report.ai_processed_chunks == 25
    assert result.report.fallback_processed_chunks == 0
    assert result.report.linked_chunks == 3
    assert result.report.knowledge_point_count == 1
