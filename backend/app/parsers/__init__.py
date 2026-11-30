"""Document parsing dispatch."""

from __future__ import annotations

from pathlib import Path

from .common import ParsedBlock, ParsedDocument, blocks_from_text, dedupe_blocks, split_long_text

SUPPORTED_SOURCE_TYPES = ("pdf", "docx", "pptx", "txt", "md", "xlsx", "paste")

_ALIASES = {
    "pdf": "pdf",
    "docx": "docx",
    "doc": "docx",
    "pptx": "pptx",
    "ppt": "pptx",
    "txt": "txt",
    "text": "txt",
    "md": "md",
    "markdown": "md",
    "xlsx": "xlsx",
    "xlsm": "xlsx",
    "xls": "xlsx",
    "paste": "paste",
}

ACCEPTED_UPLOAD_SUFFIXES = (".pdf", ".docx", ".pptx", ".txt", ".md", ".markdown", ".xlsx")


class UnsupportedDocument(ValueError):
    """Raised when a file type cannot be parsed."""


def detect_source_type(filename: str) -> str:
    suffix = Path(filename).suffix.lower().lstrip(".")
    source = _ALIASES.get(suffix)
    if not source:
        raise UnsupportedDocument(f"暂不支持的文件类型：.{suffix or '未知'}")
    return source


def parse_document(path: Path, source_type: str) -> ParsedDocument:
    source = _ALIASES.get(source_type.lower(), source_type.lower())
    if source == "pdf":
        from .pdf import parse_pdf

        document = parse_pdf(path)
    elif source == "docx":
        from .docx import parse_docx

        document = parse_docx(path)
    elif source == "pptx":
        from .pptx import parse_pptx

        document = parse_pptx(path)
    elif source == "xlsx":
        from .xlsx import parse_xlsx

        document = parse_xlsx(path)
    elif source in {"txt", "md"}:
        raw = _read_text_file(path)
        document = ParsedDocument(blocks=blocks_from_text(raw, use_headings=True))
    else:
        raise UnsupportedDocument(f"暂不支持的解析类型：{source_type}")

    document.blocks = _normalise(document.blocks)
    return document


def parse_plain_text(text: str) -> ParsedDocument:
    document = ParsedDocument(blocks=blocks_from_text(text, use_headings=True))
    document.blocks = _normalise(document.blocks)
    return document


def _normalise(blocks: list[ParsedBlock]) -> list[ParsedBlock]:
    out: list[ParsedBlock] = []
    for block in dedupe_blocks(blocks):
        pieces = split_long_text(block.text, 2400)
        for piece in pieces:
            out.append(ParsedBlock(text=piece, heading=block.heading))
    return out


def _read_text_file(path: Path) -> str:
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "big5", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


__all__ = [
    "ACCEPTED_UPLOAD_SUFFIXES",
    "ParsedBlock",
    "ParsedDocument",
    "SUPPORTED_SOURCE_TYPES",
    "UnsupportedDocument",
    "detect_source_type",
    "parse_document",
    "parse_plain_text",
]
