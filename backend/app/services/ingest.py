"""Ingestion pipeline: parse → normalise → chunk → extract knowledge points."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import delete, select

from ..config import UPLOAD_DIR, get_settings
from ..constants import (
    MATERIAL_EXTRACTING,
    MATERIAL_FAILED,
    MATERIAL_PARSING,
    MATERIAL_READY,
)
from ..db import db_session
from ..models import ChunkKP, KnowledgePoint, Material, MaterialChunk
from ..parsers import ParsedBlock, parse_document, parse_plain_text
from ..parsers.common import split_long_text
from ..services.llm import LLMError, llm_service
from ..services.llm.contracts import KPExtraction
from ..services.textutil import extract_terms, truncate

Progress = Callable[[int, str, str], None]

BATCH_SIZE = 10
MAX_CHUNKS = 160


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
        if merged and len(chunk["text"]) < 160:
            merged[-1]["text"] = f"{merged[-1]['text']}\n{chunk['text']}"
            if not merged[-1]["heading"]:
                merged[-1]["heading"] = chunk["heading"]
            continue
        merged.append(chunk)
    return merged[:MAX_CHUNKS]


# ── material creation ───────────────────────────────────────
def save_uploaded_file(material_id: str, filename: str, source) -> Path:  # noqa: ANN001
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    suffix = Path(filename).suffix.lower() or ".bin"
    target = UPLOAD_DIR / f"{material_id}{suffix}"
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
        material.status = MATERIAL_PARSING
        material.error = ""
        source_type = material.source_type
        stored_path = material.stored_path
        subject_id = material.subject_id
        session.add(material)

    report(5, "解析", "正在解析文档结构…")

    if source_type == "paste":
        text = _read_paste_text(stored_path)
        document = parse_plain_text(text)
    else:
        document = parse_document(Path(stored_path), source_type)

    blocks = document.blocks
    if not blocks:
        raise ValueError("文档中没有可用的文字内容（可能是扫描件或空文件）")

    chunks = build_chunks(blocks, settings.chunk_target_chars)
    if not chunks:
        raise ValueError("文档切分后没有产出有效内容")

    report(20, "切分", f"已切分为 {len(chunks)} 段，正在建立索引…")

    with db_session() as session:
        old_chunk_ids = list(
            session.scalars(select(MaterialChunk.id).where(MaterialChunk.material_id == material_id))
        )
        if old_chunk_ids:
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

    kp_details = _extract_knowledge_points(
        chunks=chunks, chunk_ids=chunk_ids, report=report
    )

    with db_session() as session:
        _persist_knowledge_points(session, subject_id, kp_details)
        material = session.get(Material, material_id)
        assert material is not None
        material.kp_count = len(kp_details)
        material.status = MATERIAL_READY
        material.error = ""
        session.add(material)

    report(100, "完成", f"已就绪：{len(chunks)} 段文本，{len(kp_details)} 个知识点")


def _read_paste_text(stored_path: str) -> str:
    path = Path(stored_path)
    if not path.exists():
        raise ValueError("粘贴的文本记录已丢失，请重新创建")
    return path.read_text(encoding="utf-8", errors="replace")


def _format_chunks_for_prompt(chunks: list[dict], indices: range, char_budget: int = 9000) -> str:
    parts: list[str] = []
    total = 0
    for index in indices:
        chunk = chunks[index]
        heading = (chunk.get("heading") or "").strip()
        block = f"[{index}]（{heading or '无标题'}）\n{chunk['text']}"
        if total + len(block) > char_budget:
            break
        parts.append(block)
        total += len(block)
    return "\n\n".join(parts)


def _extract_knowledge_points(
    *,
    chunks: list[dict],
    chunk_ids: list[str],
    report: Progress,
) -> list[dict]:
    service = llm_service()
    collected: dict[str, dict] = {}
    starts = list(range(0, len(chunks), BATCH_SIZE))[:8]
    batches = [range(start, min(start + BATCH_SIZE, len(chunks))) for start in starts]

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
                temperature=0.1,
                max_tokens=1600,
                mock_context=payload,
                chunks=_format_chunks_for_prompt(chunks, indices),
            )
        except LLMError:
            continue

        for item in result.knowledge_points:
            name = (item.name or "").strip()
            if not (2 <= len(name) <= 40):
                continue
            detail = collected.setdefault(
                name,
                {"name": name, "summary": "", "importance": 0.5, "chunk_kp_pairs": []},
            )
            if item.summary and len(item.summary) > len(detail["summary"]):
                detail["summary"] = truncate(item.summary, 120)
            detail["importance"] = max(detail["importance"], min(0.9, max(0.2, item.importance)))
            for local_index in item.chunk_indices:
                if 0 <= local_index < len(chunks):
                    pair = (chunk_ids[local_index], 1.0)
                    if pair not in detail["chunk_kp_pairs"]:
                        detail["chunk_kp_pairs"].append(pair)
            if not detail["chunk_kp_pairs"] and indices:
                detail["chunk_kp_pairs"].append((chunk_ids[indices[0]], 0.6))

    if not collected:
        report(88, "知识点", "AI 未返回可用结果，改用本地关键词兜底…")
        collected = _fallback_knowledge_points(chunks, chunk_ids)

    report(90, "知识点", f"已识别 {len(collected)} 个知识点，正在写入…")
    details = sorted(collected.values(), key=lambda d: (-d["importance"], d["name"]))
    for detail in details:
        if not detail["summary"]:
            detail["summary"] = f"与「{detail['name']}」相关的核心概念。"
    return details[:40]


def _fallback_knowledge_points(chunks: list[dict], chunk_ids: list[str]) -> dict[str, dict]:
    collected: dict[str, dict] = {}
    for index, chunk in enumerate(chunks[:24]):
        heading = (chunk.get("heading") or "").strip()
        terms = [heading] if 2 <= len(heading) <= 20 else []
        terms += extract_terms(chunk["text"], top_n=3)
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
    return dict(list(collected.items())[:20])


def _persist_knowledge_points(session, subject_id: str, details: list[dict]) -> None:  # noqa: ANN001
    existing = {
        kp.name: kp
        for kp in session.scalars(select(KnowledgePoint).where(KnowledgePoint.subject_id == subject_id))
    }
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
        session.flush()
        for chunk_id, weight in detail["chunk_kp_pairs"]:
            exists = session.scalar(
                select(ChunkKP).where(ChunkKP.chunk_id == chunk_id, ChunkKP.kp_id == kp.id)
            )
            if exists is None:
                session.add(ChunkKP(chunk_id=chunk_id, kp_id=kp.id, weight=weight))


def mark_failed(material_id: str, error: str) -> None:
    with db_session() as session:
        material = session.get(Material, material_id)
        if material is None:
            return
        material.status = MATERIAL_FAILED
        material.error = error[:800]
        session.add(material)
