"""DOCX parsing that keeps heading structure."""

from __future__ import annotations

from pathlib import Path

from .common import ParsedBlock, ParsedDocument, clean_line, heading_title
from .limits import TextBudget


def parse_docx(path: Path) -> ParsedDocument:
    from docx import Document
    from docx.table import Table

    document = Document(str(path))
    budget = TextBudget()
    blocks: list[ParsedBlock] = []
    heading = ""
    buffer: list[str] = []

    def flush() -> None:
        nonlocal buffer
        body = "\n".join(buffer).strip()
        if body:
            blocks.append(ParsedBlock(text=body, heading=heading))
        buffer = []

    # Paragraphs and tables share the same body order. Reading them separately
    # moves every table to the end and attributes it to the final heading.
    for element in document.iter_inner_content():
        if isinstance(element, Table):
            flush()
            rows: list[str] = []
            for row in element.rows:
                # Merged Word cells share an XML element; keep equal text in
                # distinct cells while emitting each merged cell once per row.
                seen_tcs: set[int] = set()
                cells: list[str] = []
                for cell in row.cells:
                    tc_id = id(cell._tc)
                    if tc_id in seen_tcs:
                        continue
                    seen_tcs.add(tc_id)
                    text = clean_line(budget.add(cell.text))
                    if text:
                        cells.append(text)
                if cells:
                    rows.append(" ｜ ".join(cells))
            if rows:
                blocks.append(ParsedBlock(text="\n".join(rows), heading=heading or "表格"))
            continue

        paragraph = element
        text = clean_line(budget.add(paragraph.text))
        if not text:
            continue
        style = (getattr(paragraph.style, "name", "") or "").lower()
        is_heading = "heading" in style or "title" in style or style in {"标题", "标题 1"}
        if is_heading and len(text) <= 60:
            flush()
            heading = heading_title(text) or text[:60]
            continue
        buffer.append(text)
        if len("\n".join(buffer)) > 1500:
            flush()
    flush()

    if not blocks:
        # These paragraphs were already counted above, including headings.
        for paragraph in document.paragraphs:
            text = clean_line(paragraph.text)
            if text:
                blocks.append(ParsedBlock(text=text))

    return ParsedDocument(blocks=blocks)
