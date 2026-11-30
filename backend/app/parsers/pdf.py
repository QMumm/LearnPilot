"""PDF parsing via pdfplumber with a layout-tolerant fallback."""

from __future__ import annotations

from pathlib import Path

from .common import ParsedBlock, ParsedDocument, blocks_from_text, clean_line


def parse_pdf(path: Path) -> ParsedDocument:
    pages: list[str] = []
    page_count = 0
    try:
        import pdfplumber

        with pdfplumber.open(str(path)) as pdf:
            page_count = len(pdf.pages)
            for page in pdf.pages:
                text = page.extract_text(layout=False) or page.extract_text() or ""
                pages.append(text)
    except Exception:
        pages = []

    if not any(page.strip() for page in pages):
        pages = _fallback_pages(path)

    blocks: list[ParsedBlock] = []
    for index, page_text in enumerate(pages):
        if not page_text.strip():
            continue
        cleaned = _strip_page_noise(page_text)
        page_blocks = blocks_from_text(cleaned)
        for block in page_blocks:
            if not block.heading:
                block.heading = f"第 {index + 1} 页"
        blocks.extend(page_blocks)

    return ParsedDocument(blocks=blocks, page_count=page_count or len(pages))


def _fallback_pages(path: Path) -> list[str]:
    try:
        from pypdf import PdfReader  # type: ignore[import-not-found]

        reader = PdfReader(str(path))
        return [(page.extract_text() or "") for page in reader.pages]
    except Exception:
        return []


def _strip_page_noise(text: str) -> str:
    """Drop repeated headers/footers and page numbers."""
    lines = [clean_line(line) for line in text.splitlines()]
    kept: list[str] = []
    for line in lines:
        if not line:
            continue
        if len(line) <= 4 and line.isdigit():
            continue
        if len(line) <= 10 and line.replace("-", "").replace("—", "").strip().isdigit():
            continue
        if line.startswith(("第 ", "第")) and line.rstrip("页").endswith(("/", "页")):
            continue
        kept.append(line)
    return "\n".join(kept)
