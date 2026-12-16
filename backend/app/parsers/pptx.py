"""PPTX parsing — one block per slide, including tables and grouped shapes."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

from .common import ParsedBlock, ParsedDocument, clean_line
from .limits import DocumentLimitExceeded, TextBudget, check_page_count
from ..config import get_settings

MAX_GROUP_DEPTH = 64


def _iter_shapes(shapes: Iterable) -> Iterable:
    stack = [iter(shapes)]
    while stack:
        try:
            shape = next(stack[-1])
        except StopIteration:
            stack.pop()
            continue
        nested = getattr(shape, "shapes", None)
        if nested is not None:
            if get_settings().auth_enabled and len(stack) > MAX_GROUP_DEPTH:
                raise DocumentLimitExceeded("幻灯片分组嵌套超过服务器上限，请简化分组后重新导入")
            stack.append(iter(nested))
        else:
            yield shape


def _table_lines(table, budget: TextBudget | None = None) -> list[str]:  # noqa: ANN001
    budget = budget or TextBudget()
    lines: list[str] = []
    for row in table.rows:
        cells: list[str] = []
        seen_tc: set[int] = set()
        for cell in row.cells:
            tc_key = id(getattr(cell, "_tc", cell))
            if tc_key in seen_tc:
                continue
            seen_tc.add(tc_key)
            text = clean_line(budget.add(cell.text))
            if text:
                cells.append(text)
        if cells:
            lines.append(" | ".join(cells))
    return lines


def parse_pptx(path: Path) -> ParsedDocument:
    from pptx import Presentation

    presentation = Presentation(str(path))
    page_count = len(presentation.slides)
    check_page_count(page_count)
    budget = TextBudget()
    blocks: list[ParsedBlock] = []

    for index, slide in enumerate(presentation.slides):
        title = ""
        lines: list[str] = []
        for shape in _iter_shapes(slide.shapes):
            if getattr(shape, "has_table", False):
                lines.extend(_table_lines(shape.table, budget))
                continue
            if not getattr(shape, "has_text_frame", False):
                continue
            texts = [clean_line(budget.add(p.text)) for p in shape.text_frame.paragraphs]
            texts = [t for t in texts if t]
            if not texts:
                continue
            if not title and getattr(shape, "is_placeholder", False) and len(" ".join(texts)) <= 60:
                title = " ".join(texts)
                continue
            lines.extend(texts)

        if not lines and not title:
            continue
        blocks.append(
            ParsedBlock(text="\n".join(lines) or title, heading=title or f"第 {index + 1} 页")
        )

    return ParsedDocument(blocks=blocks, page_count=page_count)
