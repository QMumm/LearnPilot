"""Chunk retrieval: BM25 over character bigrams (no external index needed)."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import threading

from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from ..constants import MATERIAL_READY
from ..db import db_session
from ..models import ChunkKP, KnowledgePoint, Material, MaterialChunk
from ..services.textutil import bigram_tokens, bm25_scores, truncate
from ..tenancy import current_namespace

_CACHE: dict[tuple[str, str], tuple[tuple[int, str], list[dict]]] = {}
_CACHE_LOCK = threading.Lock()
_MAX_CACHED_SUBJECTS = 32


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


def _version_in_session(session, subject_id: str) -> tuple[int, str]:  # noqa: ANN001
    row = session.execute(
        select(func.count(MaterialChunk.id), func.max(Material.updated_at))
        .select_from(MaterialChunk)
        .join(Material, Material.id == MaterialChunk.material_id)
        .where(Material.subject_id == subject_id, Material.status == MATERIAL_READY)
    ).one()
    return (int(row[0] or 0), str(row[1] or ""))


def _load_docs(subject_id: str) -> list[dict]:
    cache_key = (current_namespace(), subject_id)
    with db_session() as session:
        version = _version_in_session(session, subject_id)
        with _CACHE_LOCK:
            cached = _CACHE.get(cache_key)
            if cached and cached[0] == version:
                return cached[1]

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
    with _CACHE_LOCK:
        if len(_CACHE) >= _MAX_CACHED_SUBJECTS and cache_key not in _CACHE:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[cache_key] = (version, docs)
    return docs


def invalidate_cache(subject_id: str | None = None) -> None:
    with _CACHE_LOCK:
        if subject_id is None:
            for key in list(_CACHE):
                if key[0] == current_namespace():
                    _CACHE.pop(key, None)
        else:
            _CACHE.pop((current_namespace(), subject_id), None)


def search_chunks(
    subject_id: str,
    query: str,
    *,
    top_k: int = 12,
    kp_ids: list[str] | None = None,
    strict_kp: bool = False,
    material_ids: list[str] | None = None,
    prefer_neighbours: int = 1,
) -> list[RetrievedChunk]:
    docs = _load_docs(subject_id)
    if material_ids is not None:
        allowed = set(material_ids)
        docs = [doc for doc in docs if doc["material_id"] in allowed]
    if not docs:
        return []

    pool = docs
    if kp_ids or strict_kp:
        kp_set = set(kp_ids or [])
        filtered = [doc for doc in docs if kp_set.intersection(doc["kp_ids"])]
        # Targeted training must keep this scope even when only one source
        # chunk is linked. Neighbour expansion below uses the same pool.
        if strict_kp or len(filtered) >= min(top_k, 3):
            pool = filtered
    if not pool:
        return []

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


def context_chunks(chunks: list[RetrievedChunk], *, budget: int = 9000) -> list[RetrievedChunk]:
    """Use the same bounded source text for both providers and citations."""
    selected: list[RetrievedChunk] = []
    total = 0
    for index, chunk in enumerate(chunks):
        title = chunk.heading or chunk.material_title
        body = truncate(chunk.text, 1200, ellipsis="…")
        piece = f"[{index}]（{title}）\n{body}"
        separator_size = 2 if selected else 0
        if total + separator_size + len(piece) > budget:
            break
        selected.append(replace(chunk, text=body))
        total += separator_size + len(piece)
    return selected


def build_context(chunks: list[RetrievedChunk], *, budget: int = 9000) -> str:
    return "\n\n".join(
        f"[{index}]（{chunk.heading or chunk.material_title}）\n{chunk.text}"
        for index, chunk in enumerate(context_chunks(chunks, budget=budget))
    )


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
    "context_chunks",
    "invalidate_cache",
    "mock_chunk_payload",
    "search_chunks",
]
_ = aliased
