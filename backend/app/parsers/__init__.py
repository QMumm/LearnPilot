"""Document parsing dispatch."""

from __future__ import annotations

from pathlib import Path

from .common import ParsedBlock, ParsedDocument, blocks_from_text, dedupe_blocks, split_long_text
from .limits import DocumentLimitExceeded, check_char_count, check_office_archive
from ..config import get_settings

SUPPORTED_SOURCE_TYPES = ("pdf", "docx", "pptx", "txt", "md", "xlsx", "paste")

_ALIASES = {
    "pdf": "pdf",
    "docx": "docx",
    "pptx": "pptx",
    "txt": "txt",
    "text": "txt",
    "md": "md",
    "markdown": "md",
    "xlsx": "xlsx",
    "paste": "paste",
}

_LEGACY_OFFICE_HINTS = {
    "doc": "旧版 .doc 暂不支持，请先在 Office / WPS 中另存为 .docx",
    "ppt": "旧版 .ppt 暂不支持，请先在 Office / WPS 中另存为 .pptx",
    "xls": "旧版 .xls 暂不支持，请先在 Office / WPS 中另存为 .xlsx",
}

ACCEPTED_UPLOAD_SUFFIXES = (".pdf", ".docx", ".pptx", ".txt", ".md", ".markdown", ".xlsx")


class UnsupportedDocument(ValueError):
    """Raised when a file type cannot be parsed."""


def detect_source_type(filename: str) -> str:
    suffix = Path(filename).suffix.lower().lstrip(".")
    if suffix in _LEGACY_OFFICE_HINTS:
        raise UnsupportedDocument(_LEGACY_OFFICE_HINTS[suffix])
    source = _ALIASES.get(suffix)
    if not source:
        raise UnsupportedDocument(f"暂不支持的文件类型：.{suffix or '未知'}")
    return source


def parse_document(path: Path, source_type: str) -> ParsedDocument:
    source = _ALIASES.get(source_type.lower(), source_type.lower())
    if source in {"docx", "pptx", "xlsx"}:
        check_office_archive(path)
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
        check_char_count(len(raw))
        document = ParsedDocument(blocks=blocks_from_text(raw, use_headings=True))
    else:
        raise UnsupportedDocument(f"暂不支持的解析类型：{source_type}")

    check_char_count(sum(len(block.text) for block in document.blocks))
    document.blocks = _normalise(document.blocks)
    return document


def parse_plain_text(text: str) -> ParsedDocument:
    check_char_count(len(text))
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
    settings = get_settings()
    if settings.auth_enabled:
        # Every supported encoding uses at most four bytes per code point,
        # plus the optional UTF-8 BOM. Bound reads before allocating/decoding
        # the whole file, including reparses after an operator lowers limits.
        max_bytes = settings.document_max_chars * 4 + 3
        with path.open("rb") as handle:
            data = handle.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise DocumentLimitExceeded("文档文字量超过服务器上限，请拆分资料")
    else:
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
