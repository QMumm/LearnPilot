"""Text utilities shared by parsing, retrieval, the offline mock model and grading.

Everything here is deterministic and dependency free so behaviour is testable.
"""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from collections import Counter

SENTENCE_END = "。！？!?；;\n"
CLAUSE_SEP = "。！？!?；;，,、：:（）()【】[]《》<>\"'“”‘’ \t\r\n"

_PUNCT_RE = re.compile(r"[\s\u3000]+")
_SENT_SPLIT_RE = re.compile(r"(?<=[。！？!?；;])|\n+")

STOPWORDS = {
    "我们",
    "你们",
    "他们",
    "这个",
    "那个",
    "这些",
    "那些",
    "可以",
    "因此",
    "所以",
    "但是",
    "如果",
    "进行",
    "通过",
    "以及",
    "一个",
    "没有",
    "不是",
    "就是",
    "这种",
    "其中",
    "由于",
    "方面",
    "问题",
    "方法",
    "内容",
    "情况",
    "时候",
    "需要",
    "应该",
    "能够",
    "可能",
    "主要",
    "基本",
    "不同",
    "各种",
    "以下",
    "如下",
    "例如",
    "表示",
    "具有",
    "对于",
    "关于",
    "并且",
    "或者",
    "而且",
    "然后",
    "这样",
    "那样",
    "十分",
    "非常",
    "其次",
    "首先",
    "最后",
}


def collapse_ws(text: str) -> str:
    return _PUNCT_RE.sub(" ", text).strip()


def split_sentences(text: str, *, min_len: int = 1) -> list[str]:
    """Split Chinese/English prose into sentence-ish units."""
    pieces: list[str] = []
    for raw in _SENT_SPLIT_RE.split(text):
        candidate = raw.strip()
        if candidate and len(candidate) >= min_len:
            pieces.append(candidate)
    return pieces


def _is_cjk(ch: str) -> bool:
    return "\u4e00" <= ch <= "\u9fff"


def cjk_windows(text: str, width: int) -> list[tuple[int, str]]:
    """All CJK-only windows of ``width`` characters, with their start offset."""
    out: list[tuple[int, str]] = []
    for start in range(0, max(0, len(text) - width + 1)):
        window = text[start : start + width]
        if all(_is_cjk(ch) or ch.isalnum() for ch in window) and any(_is_cjk(ch) for ch in window):
            out.append((start, window))
    return out


def extract_terms(
    text: str, *, top_n: int = 12, min_len: int = 2, max_len: int = 8
) -> list[str]:
    """Greedy n-gram keyword extraction that works well for Chinese.

    Repeated n-grams are preferred; longer phrases win ties, and selected spans
    are masked so results do not overlap.
    """
    text = text.strip()
    if not text:
        return []

    taken = [False] * len(text)
    candidates: list[tuple[float, int, str]] = []
    for n in range(max_len, min_len - 1, -1):
        counts = Counter(window for _, window in cjk_windows(text, n))
        for term, count in counts.items():
            if term in STOPWORDS or len(term) != n:
                continue
            if any(bad in term for bad in STOPWORDS if len(bad) >= 3):
                continue
            threshold = 2 if n >= 4 else 3
            if count < threshold:
                continue
            score = count * (1.0 + (n - min_len) * 0.35)
            candidates.append((score, n, term))

    candidates.sort(key=lambda item: (-item[0], -item[1], item[2]))
    kept: list[str] = []
    for _score, n, term in candidates:
        if len(kept) >= top_n:
            break
        for start in range(0, len(text) - n + 1):
            if text[start : start + n] != term:
                continue
            span = range(start, start + n)
            if any(taken[i] for i in span):
                continue
            for i in span:
                taken[i] = True
            kept.append(term)
            break
    return kept


def normalize_answer(text: str) -> str:
    """Aggressive normalization for answer comparison (width, case, punctuation)."""
    if text is None:
        return ""
    value = unicodedata.normalize("NFKC", str(text)).casefold()
    value = re.sub(r"[\s\u3000]+", "", value)
    value = re.sub(r"[，,。.、；;：:！!？?\"'“”‘’（）()\[\]【】<>《》\-—_/\\|]+", "", value)
    return value


def bigram_tokens(text: str) -> list[str]:
    """Character bigrams plus ASCII words — the retrieval index unit."""
    normalized = unicodedata.normalize("NFKC", text).casefold()
    tokens: list[str] = []
    for word in re.findall(r"[a-z0-9_]{2,}", normalized):
        tokens.append(word)
    cjk_only = "".join(ch if _is_cjk(ch) else " " for ch in normalized)
    for block in cjk_only.split():
        if len(block) == 1:
            tokens.append(block)
        for i in range(len(block) - 1):
            tokens.append(block[i : i + 2])
    return tokens


def keyword_overlap(response: str, keywords: list[str]) -> tuple[int, int]:
    """How many keywords appear in the response, as (hit, total)."""
    norm = normalize_answer(response)
    hits = 0
    for keyword in keywords:
        key = normalize_answer(keyword)
        if key and key in norm:
            hits += 1
    return hits, len(keywords)


def stable_seed(*parts: str) -> int:
    digest = hashlib.sha256("||".join(parts).encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")


def bm25_scores(
    query_tokens: list[str],
    docs: list[tuple[str, list[str]]],
    *,
    k1: float = 1.5,
    b: float = 0.75,
) -> dict[str, float]:
    """BM25 over pre-tokenized documents. ``docs`` is ``[(doc_id, tokens)]``."""
    if not docs or not query_tokens:
        return {}
    avgdl = sum(len(tokens) for _, tokens in docs) / len(docs) or 1.0
    doc_freq: Counter[str] = Counter()
    for _, tokens in docs:
        doc_freq.update(set(tokens))
    total = len(docs)
    scores: dict[str, float] = {}
    query_counts = Counter(query_tokens)
    for doc_id, tokens in docs:
        length = len(tokens) or 1
        tf = Counter(tokens)
        score = 0.0
        for term, qcount in query_counts.items():
            freq = tf.get(term, 0)
            if not freq:
                continue
            idf = math.log(1 + (total - doc_freq[term] + 0.5) / (doc_freq[term] + 0.5))
            denom = freq + k1 * (1 - b + b * length / avgdl)
            score += qcount * idf * (freq * (k1 + 1)) / denom
        if score > 0:
            scores[doc_id] = score
    return scores


def truncate(text: str, limit: int, ellipsis: str = "…") -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - len(ellipsis))] + ellipsis
