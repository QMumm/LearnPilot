"""PPTX parsing — one block per slide, title used as heading."""

from __future__ import annotations

from pathlib import Path

from .common import ParsedBlock, ParsedDocument, clean_line


def parse_pptx(path: Path) -> ParsedDocument:
    from pptx import Presentation

    presentation = Presentation(str(path))
    blocks: list[ParsedBlock] = []

    for index, slide in enumerate(presentation.slides):
        title = ""
        lines: list[str] = []
        for shape in slide.shapes:
            if not getattr(shape, "has_text_frame", False):
                continue
            texts = [clean_line(p.text) for p in shape.text_frame.paragraphs]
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

    return ParsedDocument(blocks=blocks, page_count=len(presentation.slides._sldIdLst))
