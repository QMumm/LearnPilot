"""Public document limits apply before expensive extraction and normalization."""

from pathlib import Path
import re
from types import SimpleNamespace
import zipfile

import pytest

from app.config import get_settings
from app.parsers import parse_document
from app.parsers.limits import DocumentLimitExceeded


@pytest.fixture
def public_limits(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "auth_enabled", True)
    monkeypatch.setattr(settings, "document_max_chars", 1000)
    monkeypatch.setattr(settings, "document_max_pages", 2)
    return settings


def test_ppt_slide_count_is_checked_before_extracting_text(public_limits, tmp_path, monkeypatch):
    from pptx import Presentation
    from app.parsers import pptx as parser

    presentation = Presentation()
    for _ in range(3):
        presentation.slides.add_slide(presentation.slide_layouts[6])
    path = tmp_path / "too-many-slides.pptx"
    presentation.save(path)
    visits = []
    original = parser._iter_shapes

    def track(shapes):
        visits.append(True)
        return original(shapes)

    monkeypatch.setattr(parser, "_iter_shapes", track)
    with pytest.raises(DocumentLimitExceeded, match="页数"):
        parse_document(path, "pptx")
    assert visits == []


def test_docx_heading_only_text_cannot_bypass_character_limit(public_limits, tmp_path):
    from docx import Document

    document = Document()
    for index in range(80):
        document.add_heading(f"第{index}节 资料内容及复习说明", level=1)
    document.add_paragraph("只保留一小段正文。")
    path = tmp_path / "headings.docx"
    document.save(path)
    with pytest.raises(DocumentLimitExceeded, match="文字量"):
        parse_document(path, "docx")


def test_docx_stops_on_budget_instead_of_visiting_all_paragraphs(public_limits, monkeypatch):
    import docx

    visits = []

    def paragraphs():
        for _ in range(100):
            visits.append(True)
            yield SimpleNamespace(text="正文" * 300, style=SimpleNamespace(name="Normal"))

    monkeypatch.setattr(docx, "Document", lambda _path: SimpleNamespace(iter_inner_content=paragraphs))
    from app.parsers.docx import parse_docx

    with pytest.raises(DocumentLimitExceeded, match="文字量"):
        parse_docx(Path("memory.docx"))
    assert len(visits) == 2


@pytest.mark.parametrize("source_type", ["txt", "md"])
def test_text_character_budget_is_checked_before_building_blocks(public_limits, tmp_path, monkeypatch, source_type):
    from app import parsers

    path = tmp_path / ("large." + source_type)
    path.write_text("正文" * 501, encoding="utf-8")
    visits = []
    original = parsers.blocks_from_text

    def track(*args, **kwargs):
        visits.append(True)
        return original(*args, **kwargs)

    monkeypatch.setattr(parsers, "blocks_from_text", track)
    with pytest.raises(DocumentLimitExceeded, match="文字量"):
        parse_document(path, source_type)
    assert visits == []


def test_ppt_titles_count_toward_character_budget(public_limits, tmp_path, monkeypatch):
    from pptx import Presentation

    monkeypatch.setattr(public_limits, "document_max_pages", 100)
    presentation = Presentation()
    for index in range(50):
        slide = presentation.slides.add_slide(presentation.slide_layouts[1])
        slide.shapes.title.text = f"第{index}讲 " + "学习资料" * 6
        slide.placeholders[1].text = "正文内容。"
    path = tmp_path / "titles.pptx"
    presentation.save(path)
    with pytest.raises(DocumentLimitExceeded, match="文字量"):
        parse_document(path, "pptx")


def test_deep_ppt_groups_are_a_controlled_limit_error(public_limits):
    from app.parsers.pptx import _iter_shapes

    leaf = SimpleNamespace(has_text_frame=False)
    for _ in range(100):
        leaf = SimpleNamespace(shapes=[leaf])
    with pytest.raises(DocumentLimitExceeded, match="嵌套"):
        list(_iter_shapes([leaf]))


def test_heading_only_docx_within_budget_does_not_double_count_fallback(public_limits, tmp_path):
    from docx import Document

    document = Document()
    for index in range(30):
        document.add_heading(f"第{index}讲 " + "学习资料" * 4, level=1)
    path = tmp_path / "headings-within-budget.docx"
    document.save(path)
    parsed = parse_document(path, "docx")
    assert len(parsed.blocks) == 30


def test_ppt_deep_groups_are_iterative_in_local_mode(public_limits, monkeypatch):
    from app.parsers.pptx import _iter_shapes

    monkeypatch.setattr(public_limits, "auth_enabled", False)
    leaf = SimpleNamespace(has_text_frame=True)
    expected = leaf
    for _ in range(2000):
        leaf = SimpleNamespace(shapes=[leaf])
    assert list(_iter_shapes([leaf])) == [expected]


@pytest.mark.parametrize("source_type", ["txt", "md"])
def test_text_files_cannot_hide_budget_in_heading_lines(public_limits, tmp_path, source_type):
    path = tmp_path / ("headings." + source_type)
    path.write_text("\n".join(f"# 第{index}讲 学习资料内容及复习说明" for index in range(80)) + "\n正文内容。", encoding="utf-8")
    with pytest.raises(DocumentLimitExceeded, match="文字量"):
        parse_document(path, source_type)


def test_xlsx_whitespace_cannot_disappear_before_character_accounting(public_limits, tmp_path):
    from openpyxl import Workbook

    workbook = Workbook()
    workbook.active.append([" " * 1001, "一小段正文"])
    path = tmp_path / "whitespace.xlsx"
    workbook.save(path)
    workbook.close()
    with pytest.raises(DocumentLimitExceeded, match="文字量"):
        parse_document(path, "xlsx")


def test_text_read_is_bounded_before_decoding_a_large_file(public_limits, tmp_path, monkeypatch):
    path = tmp_path / "large.txt"
    path.write_bytes(b"x" * 100_000)
    original_open = Path.open
    bytes_read = []

    class Reader:
        def __init__(self, handle):
            self.handle = handle

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.handle.close()

        def read(self, size=-1):
            data = self.handle.read(size)
            bytes_read.append(len(data))
            return data

    def tracked_open(target, *args, **kwargs):
        handle = original_open(target, *args, **kwargs)
        return Reader(handle) if target == path else handle

    monkeypatch.setattr(Path, "open", tracked_open)
    with pytest.raises(DocumentLimitExceeded, match="文字量"):
        parse_document(path, "txt")
    assert sum(bytes_read) < 10_000, "The reader consumed the whole over-budget file"


def _change_sheet_dimension(path, dimension):
    with zipfile.ZipFile(path) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    sheet = files["xl/worksheets/sheet1.xml"].decode()
    replacement = "" if dimension is None else f'<dimension ref="{dimension}"/>'
    files["xl/worksheets/sheet1.xml"] = re.sub(r"<dimension[^>]*/>", replacement, sheet).encode()
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)


@pytest.mark.parametrize("dimension", [None, "A1:A1"])
def test_sparse_sheet_cannot_evade_budget_with_missing_or_false_dimension(public_limits, tmp_path, monkeypatch, dimension):
    from openpyxl import Workbook

    monkeypatch.setattr(public_limits, "spreadsheet_max_cells", 10)
    workbook = Workbook()
    workbook.active.cell(row=30, column=1, value="需要读取的正文内容")
    path = tmp_path / "sparse-unsized.xlsx"
    workbook.save(path)
    workbook.close()
    _change_sheet_dimension(path, dimension)
    with pytest.raises(DocumentLimitExceeded, match="单元格"):
        parse_document(path, "xlsx")


@pytest.mark.parametrize("public", [False, True])
def test_understated_sheet_dimension_does_not_silently_omit_content(public_limits, tmp_path, monkeypatch, public):
    from openpyxl import Workbook

    monkeypatch.setattr(public_limits, "auth_enabled", public)
    workbook = Workbook()
    workbook.active.append(["第一项正文内容", "需要保留的第二列"])
    workbook.active.append(["需要保留的第二行"])
    path = tmp_path / "wrong-dimension.xlsx"
    workbook.save(path)
    workbook.close()
    _change_sheet_dimension(path, "A1:A1")
    parsed = parse_document(path, "xlsx")
    assert "需要保留的第二列" in parsed.text
    assert "需要保留的第二行" in parsed.text


@pytest.mark.parametrize("encoding", ["utf-8-sig", "gb18030"])
def test_text_encodings_and_exact_character_boundary_remain_supported(public_limits, tmp_path, encoding):
    text = "學習資料" * 250
    path = tmp_path / "encoded.txt"
    path.write_bytes(text.encode(encoding))
    assert parse_document(path, "txt").text == text


def test_ppt_exact_page_limit_is_allowed(public_limits, tmp_path):
    from pptx import Presentation

    presentation = Presentation()
    for _ in range(2):
        presentation.slides.add_slide(presentation.slide_layouts[6])
    path = tmp_path / "two-slides.pptx"
    presentation.save(path)
    assert parse_document(path, "pptx").page_count == 2


def test_ppt_group_depth_accepts_boundary(public_limits):
    from app.parsers.pptx import MAX_GROUP_DEPTH, _iter_shapes

    expected = SimpleNamespace(has_text_frame=False)
    group = expected
    for _ in range(MAX_GROUP_DEPTH):
        group = SimpleNamespace(shapes=[group])
    assert list(_iter_shapes([group])) == [expected]
    with pytest.raises(DocumentLimitExceeded, match="嵌套"):
        list(_iter_shapes([SimpleNamespace(shapes=[group])]))


@pytest.mark.parametrize("source_type", ["docx", "pptx"])
def test_office_table_text_cannot_bypass_character_budget(public_limits, tmp_path, source_type):
    if source_type == "docx":
        from docx import Document

        document = Document()
        table = document.add_table(rows=1, cols=2)
        for cell in table.rows[0].cells:
            cell.text = "正文" * 300
        path = tmp_path / "table.docx"
        document.save(path)
    else:
        from pptx import Presentation
        from pptx.util import Inches

        document = Presentation()
        slide = document.slides.add_slide(document.slide_layouts[6])
        table = slide.shapes.add_table(1, 2, Inches(1), Inches(1), Inches(4), Inches(1)).table
        for cell in table.rows[0].cells:
            cell.text = "正文" * 300
        path = tmp_path / "table.pptx"
        document.save(path)
    with pytest.raises(DocumentLimitExceeded, match="文字量"):
        parse_document(path, source_type)
