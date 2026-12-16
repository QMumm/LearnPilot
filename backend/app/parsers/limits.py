"""Bound untrusted public document work before archive/XML expansion."""

from pathlib import Path
import zipfile

from ..config import get_settings


class DocumentLimitExceeded(ValueError):
    pass


class TextBudget:
    """Count extracted text before normalization can drop headings/whitespace."""

    def __init__(self) -> None:
        self.total = 0

    def add(self, text: str) -> str:
        self.total += len(text)
        check_char_count(self.total)
        return text


def check_office_archive(path: Path) -> None:
    settings = get_settings()
    if not settings.auth_enabled:
        return
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) > 5000 or sum(item.file_size for item in entries) > settings.document_max_expanded_mb * 1024 * 1024:
            raise DocumentLimitExceeded("文档解压后体积或内部文件数超过服务器上限，请拆分资料")


def check_char_count(total: int) -> None:
    settings = get_settings()
    if settings.auth_enabled and total > settings.document_max_chars:
        raise DocumentLimitExceeded("文档文字量超过服务器上限，请拆分资料")


def check_page_count(total: int) -> None:
    settings = get_settings()
    if settings.auth_enabled and total > settings.document_max_pages:
        raise DocumentLimitExceeded("文档页数超过服务器上限，请拆分资料")
