"""Chunk retrieval: BM25 over character bigrams (no external index needed)."""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from ..constants import MATERIAL_READY
from ..db import db_session
from ..models import ChunkKP, KnowledgePoint, Material, MaterialChunk
from ..services.textutil import bigram_tokens, bm25_scores, truncate

_CACHE: dict[str, tuple[tuple[int, str], list[dict]]] = {}


@dataclass(slots=True)
class RetrievedChunk:
    chunk_id: str
    material_id: str
    material_title: str
    ordinal: int
    heading: str
    text: str
    score: float = 0.0
    kp_ids: list[str] = field(default_factory=list)
    kp_names: list[str] = field(default_factory=list)


def _version(subject_id: str) -> tuple[int, str]:
    with db_session() as session:
        row = session.execute(
            select(func.count(MaterialChunk.id), func.max(Material.updated_at))
            .select_from(MaterialChunk)
            .join(Material, Material.id == MaterialChunk.material_id)
            .where(Material.subject_id == subject_id, Material.status == MATERIAL_READY)
        ).one()
    return (int(row[0] or 0), str(row[1] or ""))


def _load_docs(subject_id: str) -> list[dict]:
    version = _version(subject_id)
    cached = _CACHE.get(subject_id)
    if cached and cached[0] == version:
        return cached[1]

    with db_session() as session:
        rows = session.execute(
            select(MaterialChunk, Material.title, Material.id)
            .join(Material, Material.id == MaterialChunk.material_id)
            .where(Material.subject_id == subject_id, Material.status == MATERIAL_READY)
            .order_by(MaterialChunk.ordinal)
        ).all()

        kp_rows = session.execute(
            select(ChunkKP.chunk_id, KnowledgePoint.id, KnowledgePoint.name)
            .join(KnowledgePoint, KnowledgePoint.id == ChunkKP.kp_id)
            .where(KnowledgePoint.subject_id == subject_id)
        ).all()

    kp_map: dict[str, list[tuple[str, str]]] = {}
    for chunk_id, kp_id, kp_name in kp_rows:
        kp_map.setdefault(chunk_id, []).append((kp_id, kp_name))

    docs: list[dict] = []
    for chunk, material_title, material_id in rows:
        kp_pairs = kp_map.get(chunk.id, [])
        docs.append(
            {
                "chunk_id": chunk.id,
                "material_id": material_id,
                "material_title": material_title,
                "ordinal": chunk.ordinal,
                "heading": chunk.heading or "",
                "text": chunk.text or "",
                "tokens": bigram_tokens(f"{chunk.heading or ''}\n{chunk.text or ''}"),
                "kp_ids": [pair[0] for pair in kp_pairs],
                "kp_names": [pair[1] for pair in kp_pairs],
            }
        )
    _CACHE[subject_id] = (version, docs)
    return docs


def invalidate_cache(subject_id: str | None = None) -> None:
    if subject_id is None:
        _CACHE.clear()
    else:
        _CACHE.pop(subject_id, None)


def search_chunks(
    subject_id: str,
    query: str,
    *,
    top_k: int = 12,
    kp_ids: list[str] | None = None,
    prefer_neighbours: int = 1,
) -> list[RetrievedChunk]:
    docs = _load_docs(subject_id)
    if not docs:
        return []

    pool = docs
    if kp_ids:
        kp_set = set(kp_ids)
        filtered = [doc for doc in docs if kp_set.intersection(doc["kp_ids"])]
        if len(filtered) >= min(top_k, 3):
            pool = filtered

    query_tokens = bigram_tokens(query) if query.strip() else []
    if query_tokens:
        scores = bm25_scores(query_tokens, [(doc["chunk_id"], doc["tokens"]) for doc in pool])
    else:
        scores = {doc["chunk_id"]: 1.0 for doc in pool[:top_k]}

    ranked = sorted(pool, key=lambda doc: scores.get(doc["chunk_id"], 0.0), reverse=True)
    matching = [doc for doc in ranked if scores.get(doc["chunk_id"], 0.0) > 0][:top_k]
    if not matching:
        matching = ranked[: min(top_k, 4)]

    chosen: dict[str, RetrievedChunk] = {
        doc["chunk_id"]: _to_chunk(doc, scores.get(doc["chunk_id"], 0.0)) for doc in matching
    }

    if prefer_neighbours > 0:
        by_key = {(doc["material_id"], doc["ordinal"]): doc for doc in pool}
        for doc in list(matching):
            for offset in range(1, prefer_neighbours + 1):
                for neighbour_ordinal in (doc["ordinal"] - offset, doc["ordinal"] + offset):
                    neighbour = by_key.get((doc["material_id"], neighbour_ordinal))
                    if neighbour and neighbour["chunk_id"] not in chosen:
                        chosen[neighbour["chunk_id"]] = _to_chunk(
                            neighbour, scores.get(neighbour["chunk_id"], 0.0) * 0.5
                        )

    return sorted(chosen.values(), key=lambda chunk: (-chunk.score, chunk.material_title, chunk.ordinal))


def _to_chunk(doc: dict, score: float) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=doc["chunk_id"],
        material_id=doc["material_id"],
        material_title=doc["material_title"],
        ordinal=doc["ordinal"],
        heading=doc["heading"],
        text=doc["text"],
        score=round(float(score), 4),
        kp_ids=list(doc["kp_ids"]),
        kp_names=list(doc["kp_names"]),
    )


def build_context(chunks: list[RetrievedChunk], *, budget: int = 9000) -> str:
    parts: list[str] = []
    total = 0
    for index, chunk in enumerate(chunks):
        title = chunk.heading or chunk.material_title
        body = truncate(chunk.text, 1200, ellipsis="…")
        piece = f"[{index}]（{title}）\n{body}"
        if total + len(piece) > budget:
            break
        parts.append(piece)
        total += len(piece)
    return "\n\n".join(parts)


def mock_chunk_payload(chunks: list[RetrievedChunk]) -> list[dict]:
    return [
        {
            "index": index,
            "heading": chunk.heading or chunk.material_title,
            "text": chunk.text,
            "kp_names": chunk.kp_names,
        }
        for index, chunk in enumerate(chunks)
    ]


__all__ = [
    "RetrievedChunk",
    "build_context",
    "invalidate_cache",
    "mock_chunk_payload",
    "search_chunks",
]
_ = aliased
