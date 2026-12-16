"""Shared parsing primitives."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..services.textutil import collapse_ws, split_sentences

_HEADING_PATTERNS = (
    re.compile(r"^#{1,6}\s*(?P<title>.+)$"),
    re.compile(r"^第[一二三四五六七八九十百0-9]+[章节讲课篇部分]\s*"),
    re.compile(r"^[一二三四五六七八九十]{1,3}[、.．]\s*"),
    re.compile(r"^\d+(\.\d+){0,3}[、.．\s]\s*\S"),
    re.compile(r"^【(?P<title>.+)】$"),
)


@dataclass(slots=True)
class ParsedBlock:
    text: str
    heading: str = ""


@dataclass(slots=True)
class ParsedDocument:
    blocks: list[ParsedBlock] = field(default_factory=list)
    page_count: int = 0

    @property
    def text(self) -> str:
        return "\n".join(block.text for block in self.blocks if block.text.strip())


def clean_line(line: str) -> str:
    line = line.replace("\u3000", " ").replace("\xa0", " ")
    line = re.sub(r"[ \t]{2,}", " ", line)
    return line.strip()


def looks_like_heading(line: str) -> bool:
    raw = line.strip()
    if not raw or len(raw) > 30:
        return False
    if raw.endswith(("。", "！", "？", "；", "，", "、", ":", "：")):
        return False
    return any(pattern.match(raw) for pattern in _HEADING_PATTERNS)


def heading_title(line: str) -> str:
    raw = line.strip()
    match = _HEADING_PATTERNS[0].match(raw)
    if match:
        return collapse_ws(match.group("title"))[:80]
    match = _HEADING_PATTERNS[-1].match(raw)
    if match:
        return collapse_ws(match.group("title"))[:80]
    return collapse_ws(raw)[:80]


def blocks_from_text(text: str, *, use_headings: bool = True) -> list[ParsedBlock]:
    """Convert plain text into heading-aware blocks, dropping obvious noise."""
    blocks: list[ParsedBlock] = []
    heading = ""
    buffer: list[str] = []

    def flush() -> None:
        nonlocal buffer
        body = "\n".join(buffer).strip()
        if body:
            blocks.append(ParsedBlock(text=body, heading=heading))
        buffer = []

    for line in text.splitlines():
        line = clean_line(line)
        if not line:
            continue
        if use_headings and looks_like_heading(line):
            flush()
            heading = heading_title(line)
            continue
        buffer.append(line)
        if len("\n".join(buffer)) > 1600:
            flush()
    flush()

    if not blocks:
        body = text.strip()
        if body:
            blocks = [ParsedBlock(text=body)]
    return blocks


def dedupe_blocks(blocks: list[ParsedBlock]) -> list[ParsedBlock]:
    seen: set[tuple[str, str]] = set()
    kept: list[ParsedBlock] = []
    for block in blocks:
        text = collapse_ws(block.text)
        key = (collapse_ws(block.heading), text)
        if not text or key in seen:
            continue
        seen.add(key)
        kept.append(block)
    return kept


def split_long_text(text: str, limit: int) -> list[str]:
    """Split overly long prose at sentence boundaries, hard-splitting as last resort."""
    if len(text) <= limit:
        return [text]
    pieces: list[str] = []
    current = ""
    for sentence in split_sentences(text):
        if len(current) + len(sentence) + 1 <= limit:
            current = f"{current}\n{sentence}".strip()
            continue
        if current:
            pieces.append(current)
            current = ""
        if len(sentence) <= limit:
            current = sentence
        else:
            for start in range(0, len(sentence), limit):
                chunk = sentence[start : start + limit]
                if len(chunk) == limit:
                    pieces.append(chunk)
                else:
                    current = chunk
    if current:
        pieces.append(current)
    return [piece for piece in pieces if piece.strip()]
