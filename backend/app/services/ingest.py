"""Ingestion pipeline: parse → normalise → chunk → extract knowledge points."""

from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import delete, select

from ..config import get_upload_dir, get_settings
from ..constants import (
    MATERIAL_EXTRACTING,
    MATERIAL_FAILED,
    MATERIAL_PARSING,
    MATERIAL_READY,
)
from ..db import db_session
from ..models import ChunkKP, KnowledgePoint, Material, MaterialChunk, OcrReview
from .ocr import NO_TEXT
from ..parsers import ParsedBlock, parse_document, parse_plain_text
from ..parsers.common import split_long_text
from ..schemas import ExtractionReport
from ..services.llm import LLMError, llm_service
from ..services.llm.contracts import KPExtraction
from ..services.textutil import extract_terms, truncate

Progress = Callable[[int, str, str], None]

BATCH_SIZE = 10
EXTRACTION_CHAR_BUDGET = 9000
MAX_KNOWLEDGE_POINTS = 40


@dataclass
class ExtractionResult:
    details: list[dict]
    report: ExtractionReport


def _noop_progress(_percent: int, _stage: str, _message: str) -> None:
    return None


# ── chunking ────────────────────────────────────────────────
def build_chunks(blocks: list[ParsedBlock], target: int) -> list[dict]:
    chunks: list[dict] = []
    current: list[str] = []
    current_len = 0
    current_heading = ""

    def flush() -> None:
        nonlocal current, current_len
        text = "\n".join(current).strip()
        if text:
            chunks.append({"heading": current_heading, "text": text})
        current = []
        current_len = 0

    for block in blocks:
        if not block.text.strip():
            continue
        pieces = (
            split_long_text(block.text, target)
            if len(block.text) > target * 1.2
            else [block.text]
        )
        for piece in pieces:
            heading_changed = bool(block.heading) and block.heading != current_heading
            if current and (current_len + len(piece) > target or heading_changed):
                flush()
            if not current:
                current_heading = block.heading or current_heading
            current.append(piece)
            current_len += len(piece)
            if current_len >= target:
                flush()
    flush()

    merged: list[dict] = []
    for chunk in chunks:
        if (
            merged
            and len(chunk["text"]) < 160
            and chunk["heading"] == merged[-1]["heading"]
            and len(merged[-1]["text"]) + 1 + len(chunk["text"]) <= target * 1.2
        ):
            merged[-1]["text"] = f"{merged[-1]['text']}\n{chunk['text']}"
            if not merged[-1]["heading"]:
                merged[-1]["heading"] = chunk["heading"]
            continue
        merged.append(chunk)
    return merged


# ── material creation ───────────────────────────────────────
def save_uploaded_file(material_id: str, filename: str, source) -> Path:  # noqa: ANN001
    upload_dir = get_upload_dir()
    upload_dir.mkdir(parents=True, exist_ok=True)
    suffix = Path(filename).suffix.lower() or ".bin"
    target = upload_dir / f"{material_id}{suffix}"
    with target.open("wb") as handle:
        shutil.copyfileobj(source, handle)
    return target


# ── pipeline ────────────────────────────────────────────────
def run_ingest(material_id: str, progress: Progress | None = None) -> None:
    report = progress or _noop_progress
    settings = get_settings()

    with db_session() as session:
        material = session.get(Material, material_id)
        if material is None:
            raise ValueError(f"资料不存在：{material_id}")
        if material.status == MATERIAL_READY:
            return
        material.status = MATERIAL_PARSING
        material.error = ""
        material.extraction_report_json = None
        source_type = material.source_type
        approved = session.scalar(select(OcrReview.pages_json).where(
            OcrReview.material_id == material_id, OcrReview.status == "confirmed"
        )) if source_type == "pdf" else None
        stored_path = material.stored_path
        subject_id = material.subject_id
        session.add(material)

    report(5, "解析", "正在解析文档结构…")

    if approved is not None:
        blocks = [ParsedBlock(text=page["text"], heading=f"第 {i} 页 · 已校对")
                  for i, page in enumerate(approved, 1) if page["text"].strip()]
        if sum(len(block.text) for block in blocks) > settings.document_max_chars:
            raise ValueError("校对稿超过当前文档文字上限，请拆分资料")
    elif source_type == "paste":
        blocks = parse_plain_text(_read_paste_text(stored_path)).blocks
    else:
        blocks = parse_document(Path(stored_path), source_type).blocks

    if not blocks:
        raise ValueError(NO_TEXT)

    chunks = build_chunks(blocks, settings.chunk_target_chars)
    if not chunks:
        raise ValueError("文档切分后没有产出有效内容")

    report(20, "切分", f"已切分为 {len(chunks)} 段，正在建立索引…")

    with db_session() as session:
        material = session.get(Material, material_id)
        if material is None or material.status == MATERIAL_READY:
            return
        old_chunk_ids = (
            select(MaterialChunk.id).where(MaterialChunk.material_id == material_id)
        )
        session.execute(delete(ChunkKP).where(ChunkKP.chunk_id.in_(old_chunk_ids)))
        session.execute(delete(MaterialChunk).where(MaterialChunk.material_id == material_id))

        chunk_rows: list[MaterialChunk] = []
        for index, chunk in enumerate(chunks):
            row = MaterialChunk(
                material_id=material_id,
                ordinal=index,
                heading=truncate(chunk["heading"] or "", 120),
                text=chunk["text"],
                char_count=len(chunk["text"]),
            )
            session.add(row)
            chunk_rows.append(row)
        session.flush()
        chunk_ids = [row.id for row in chunk_rows]
        material = session.get(Material, material_id)
        assert material is not None
        material.chunk_count = len(chunk_rows)
        material.char_count = sum(row.char_count for row in chunk_rows)
        material.status = MATERIAL_EXTRACTING
        session.add(material)

    report(30, "知识点", "正在用 AI 抽取知识点…")

    extraction = _extract_knowledge_points(
        chunks=chunks, chunk_ids=chunk_ids, report=report
    )

    with db_session() as session:
        from ..mastery_safety import lock_learning_subject

        lock_learning_subject(session, subject_id)
        material = session.get(Material, material_id)
        if material is None or material.status == MATERIAL_READY:
            return
        _persist_knowledge_points(session, subject_id, extraction.details)
        material.kp_count = len(extraction.details)
        material.extraction_report_json = extraction.report.model_dump()
        material.status = MATERIAL_READY
        material.error = ""
        session.add(material)

    message = f"已就绪：{len(chunks)} 段文本，{len(extraction.details)} 个知识点"
    if extraction.report.failed_batches:
        message += f"；{len(extraction.report.failed_batches)} 批未完成 AI 抽取，已用本地关键词补充，可重新解析"
    report(100, "完成", message)


def _read_paste_text(stored_path: str) -> str:
    path = Path(stored_path)
    if not path.exists():
        raise ValueError("粘贴的文本记录已丢失，请重新创建")
    return path.read_text(encoding="utf-8", errors="replace")


def _prompt_chunk(chunk: dict, index: int) -> str:
    heading = (chunk.get("heading") or "").strip()
    return f"[{index}]（{heading or '无标题'}）\n{chunk['text']}"


def _extraction_batches(chunks: list[dict]) -> list[range]:
    """Cover all chunks while keeping the real and mock provider inputs equal."""
    batches: list[range] = []
    start = 0
    total = 0
    for index, chunk in enumerate(chunks):
        size = len(_prompt_chunk(chunk, index))
        if size > EXTRACTION_CHAR_BUDGET:
            raise ValueError("资料单段过长，请按章节拆分后重新导入")
        separator = 2 if index > start else 0
        if index > start and (
            index - start >= BATCH_SIZE or total + separator + size > EXTRACTION_CHAR_BUDGET
        ):
            batches.append(range(start, index))
            start = index
            total = 0
            separator = 0
        total += separator + size
    if start < len(chunks):
        batches.append(range(start, len(chunks)))
    return batches


def _format_chunks_for_prompt(chunks: list[dict], indices: range) -> str:
    return "\n\n".join(_prompt_chunk(chunks[index], index) for index in indices)


def _extract_knowledge_points(
    *,
    chunks: list[dict],
    chunk_ids: list[str],
    report: Progress,
) -> ExtractionResult:
    service = llm_service()
    collected: dict[str, dict] = {}
    batches = _extraction_batches(chunks)
    failed_batches: list[int] = []
    ai_processed_chunks = 0
    fallback_processed_chunks = 0

    for batch_index, indices in enumerate(batches):
        percent = 30 + int(55 * batch_index / max(1, len(batches)))
        report(percent, "知识点", f"AI 正在抽取第 {batch_index + 1}/{len(batches)} 批知识点…")
        payload = {
            "chunks": [
                {
                    "index": i,
                    "heading": chunks[i].get("heading", ""),
                    "text": chunks[i]["text"],
                }
                for i in indices
            ],
            "max_kps": 10,
        }
        try:
            result = service.generate(
                prompt_key="extract_kps",
                schema=KPExtraction,
                purpose="extract_kps",
                max_tokens=1600,
                mock_context=payload,
                chunks=_format_chunks_for_prompt(chunks, indices),
            )
        except LLMError:
            result = KPExtraction()

        valid_details: dict[str, dict] = {}
        for item in result.knowledge_points:
            name = (item.name or "").strip()
            if not (2 <= len(name) <= 40):
                continue
            pairs = [(chunk_ids[index], 1.0) for index in dict.fromkeys(item.chunk_indices) if index in indices]
            if not pairs:
                continue
            detail = valid_details.setdefault(
                name,
                {"name": name, "summary": "", "importance": 0.5, "chunk_kp_pairs": []},
            )
            if item.summary and len(item.summary) > len(detail["summary"]):
                detail["summary"] = truncate(item.summary, 120)
            detail["importance"] = max(detail["importance"], min(0.9, max(0.2, item.importance)))
            for pair in pairs:
                if pair not in detail["chunk_kp_pairs"]:
                    detail["chunk_kp_pairs"].append(pair)

        if valid_details:
            ai_processed_chunks += len(indices)
        else:
            failed_batches.append(batch_index + 1)
            fallback_processed_chunks += len(indices)
            report(percent, "本地补充", f"第 {batch_index + 1} 批未完成 AI 抽取，正在用本地关键词补充…")
            valid_details = _fallback_knowledge_points(chunks, chunk_ids, indices)
        for name, detail in valid_details.items():
            existing = collected.get(name)
            if existing is None:
                collected[name] = detail
                continue
            if len(detail["summary"]) > len(existing["summary"]):
                existing["summary"] = detail["summary"]
            existing["importance"] = max(existing["importance"], detail["importance"])
            for pair in detail["chunk_kp_pairs"]:
                if pair not in existing["chunk_kp_pairs"]:
                    existing["chunk_kp_pairs"].append(pair)

    report(90, "知识点", f"已识别 {len(collected)} 个知识点，正在写入…")
    details = sorted(collected.values(), key=lambda d: (-d["importance"], d["name"]))
    for detail in details:
        if not detail["summary"]:
            detail["summary"] = f"与「{detail['name']}」相关的核心概念。"
    retained = details[:MAX_KNOWLEDGE_POINTS]
    return ExtractionResult(
        details=retained,
        report=ExtractionReport(
            status="complete" if not failed_batches else ("fallback" if len(failed_batches) == len(batches) else "partial"),
            total_chunks=len(chunks),
            total_batches=len(batches),
            successful_batches=len(batches) - len(failed_batches),
            failed_batches=failed_batches,
            ai_processed_chunks=ai_processed_chunks,
            fallback_processed_chunks=fallback_processed_chunks,
            linked_chunks=len({chunk_id for detail in retained for chunk_id, _ in detail["chunk_kp_pairs"]}),
            knowledge_point_count=len(retained),
            omitted_knowledge_point_count=max(0, len(details) - len(retained)),
        ),
    )


_SYNTHETIC_PAGE_HEADING_RE = re.compile(r"^第\s*\d+\s*页$")
_LATIN_TERM_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9_-]{2,24}\b")
_LATIN_STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "have", "has", "had", "not", "but", "can", "will", "into", "about", "when",
    "where", "which", "their", "there", "these", "those", "also", "more", "some",
    "such", "than", "then", "them", "they", "only", "used", "using", "between",
    "each", "other", "over", "under", "after", "before", "while", "because",
})


def _extract_latin_terms(text: str, *, top_n: int = 3) -> list[str]:
    counts: dict[str, tuple[int, str]] = {}
    for match in _LATIN_TERM_RE.finditer(text or ""):
        token = match.group(0)
        key = token.lower()
        if key in _LATIN_STOPWORDS:
            continue
        prev = counts.get(key)
        counts[key] = ((prev[0] + 1) if prev else 1, prev[1] if prev else token)
    ranked = sorted(counts.values(), key=lambda item: (-item[0], -len(item[1]), item[1]))
    return [token for _, token in ranked[:top_n]]


def _fallback_knowledge_points(
    chunks: list[dict], chunk_ids: list[str], indices: range | None = None,
) -> dict[str, dict]:
    collected: dict[str, dict] = {}
    for index in indices if indices is not None else range(len(chunks)):
        chunk = chunks[index]
        heading = (chunk.get("heading") or "").strip()
        terms = (
            [heading]
            if 2 <= len(heading) <= 20 and not _SYNTHETIC_PAGE_HEADING_RE.fullmatch(heading)
            else []
        )
        terms += extract_terms(chunk["text"], top_n=3)
        if not terms:
            terms += _extract_latin_terms(chunk["text"], top_n=3)
        if not terms:
            snippet = truncate((chunk.get("text") or "").strip().splitlines()[0] if (chunk.get("text") or "").strip() else "", 16)
            terms = [snippet or f"知识点 {index + 1}"]
        for term in dict.fromkeys(terms):
            detail = collected.setdefault(
                term,
                {
                    "name": term,
                    "summary": truncate(chunk["text"], 90),
                    "importance": 0.5,
                    "chunk_kp_pairs": [],
                },
            )
            pair = (chunk_ids[index], 1.0)
            if pair not in detail["chunk_kp_pairs"]:
                detail["chunk_kp_pairs"].append(pair)
    return collected


def _persist_knowledge_points(session, subject_id: str, details: list[dict]) -> None:  # noqa: ANN001
    existing = {
        kp.name: kp
        for kp in session.scalars(select(KnowledgePoint).where(KnowledgePoint.subject_id == subject_id))
    }
    kp_by_name: dict[str, KnowledgePoint] = {}
    for detail in details:
        kp = existing.get(detail["name"])
        if kp is None:
            kp = KnowledgePoint(
                subject_id=subject_id,
                name=detail["name"],
                summary=detail["summary"],
                importance=detail["importance"],
            )
            session.add(kp)
            existing[detail["name"]] = kp
        else:
            if detail["summary"] and len(detail["summary"]) > len(kp.summary or ""):
                kp.summary = detail["summary"]
            kp.importance = max(kp.importance or 0.5, detail["importance"])
            session.add(kp)
        kp_by_name[detail["name"]] = kp
    session.flush()

    all_chunk_ids = {
        chunk_id for detail in details for chunk_id, _weight in detail["chunk_kp_pairs"]
    }
    existing_links = (
        set(
            session.execute(
                select(ChunkKP.chunk_id, ChunkKP.kp_id).where(ChunkKP.chunk_id.in_(all_chunk_ids))
            ).all()
        )
        if all_chunk_ids
        else set()
    )
    for detail in details:
        kp = kp_by_name[detail["name"]]
        for chunk_id, weight in detail["chunk_kp_pairs"]:
            key = (chunk_id, kp.id)
            if key not in existing_links:
                existing_links.add(key)
                session.add(ChunkKP(chunk_id=chunk_id, kp_id=kp.id, weight=weight))


def mark_failed(material_id: str, error: str) -> None:
    with db_session() as session:
        material = session.get(Material, material_id)
        if material is None:
            return
        material.status = MATERIAL_FAILED
        material.error = error[:800]
        session.add(material)
