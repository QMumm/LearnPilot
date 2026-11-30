"""DOCX parsing that keeps heading structure."""

from __future__ import annotations

from pathlib import Path

from .common import ParsedBlock, ParsedDocument, clean_line, heading_title


def parse_docx(path: Path) -> ParsedDocument:
    from docx import Document

    document = Document(str(path))
    blocks: list[ParsedBlock] = []
    heading = ""
    buffer: list[str] = []

    def flush() -> None:
        nonlocal buffer
        body = "\n".join(buffer).strip()
        if body:
            blocks.append(ParsedBlock(text=body, heading=heading))
        buffer = []

    for paragraph in document.paragraphs:
        text = clean_line(paragraph.text)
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

    for table in document.tables:
        rows: list[str] = []
        for row in table.rows:
            cells = [clean_line(cell.text) for cell in row.cells]
            cells = [cell for cell in cells if cell]
            if cells:
                rows.append(" ｜ ".join(dict.fromkeys(cells)))
        if rows:
            blocks.append(ParsedBlock(text="\n".join(rows), heading=heading or "表格"))

    if not blocks:
        for paragraph in document.paragraphs:
            text = clean_line(paragraph.text)
            if text:
                blocks.append(ParsedBlock(text=text))

    return ParsedDocument(blocks=blocks)
