"""Document parsers and chunking."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.parsers import detect_source_type, parse_document
from app.parsers.common import ParsedBlock, split_long_text
from app.services.ingest import build_chunks

SAMPLE = (
    "第一章 线性表\n"
    "线性表是最基本的数据结构，元素之间是一对一的线性关系。\n"
    "顺序存储使用连续内存，随机访问的时间复杂度是 O(1)。\n"
    "链式存储通过指针连接节点，插入删除不需要移动元素。\n"
    "第二章 栈与队列\n"
    "栈是后进先出的线性表，只允许在栈顶插入和删除。\n"
    "队列是先进先出的线性表，入队在队尾，出队在队头。\n"
)


def test_detect_source_type_maps_aliases() -> None:
    assert detect_source_type("a.pdf") == "pdf"
    assert detect_source_type("a.DOCX") == "docx"
    assert detect_source_type("note.markdown") == "md"
    with pytest.raises(ValueError):
        detect_source_type("a.rar")


def test_parse_txt_detects_headings(tmp_path: Path) -> None:
    path = tmp_path / "sample.txt"
    path.write_text(SAMPLE, encoding="utf-8")
    document = parse_document(path, "txt")
    assert document.blocks
    headings = [block.heading for block in document.blocks if block.heading]
    assert any("线性表" in heading for heading in headings)


def test_parse_docx_roundtrip(tmp_path: Path) -> None:
    from docx import Document

    document = Document()
    document.add_heading("栈与队列", level=1)
    document.add_paragraph("栈是后进先出的线性表，只允许在栈顶插入和删除。")
    document.add_paragraph("队列是先进先出的线性表，入队在队尾，出队在队头。")
    path = tmp_path / "sample.docx"
    document.save(str(path))

    parsed = parse_document(path, "docx")
    text = "\n".join(block.text for block in parsed.blocks)
    assert "后进先出" in text
    assert any(block.heading == "栈与队列" for block in parsed.blocks)


def test_parse_xlsx_keeps_sheet_content(tmp_path: Path) -> None:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "题库"
    sheet.append(["题干", "答案"])
    sheet.append(["栈的特点是？", "后进先出"])
    sheet.append(["队列的特点是？", "先进先出"])
    path = tmp_path / "bank.xlsx"
    workbook.save(str(path))

    parsed = parse_document(path, "xlsx")
    text = "\n".join(block.text for block in parsed.blocks)
    assert "后进先出" in text


def test_build_chunks_respects_target_size_and_heading() -> None:
    blocks = [
        ParsedBlock(text="线性表的基本概念。" * 40, heading="线性表"),
        ParsedBlock(text="栈的基本概念。" * 40, heading="栈"),
    ]
    chunks = build_chunks(blocks, target=300)
    assert len(chunks) >= 2
    assert all(len(chunk["text"]) <= 620 for chunk in chunks)
    assert any(chunk["heading"] == "栈" for chunk in chunks)


@pytest.mark.parametrize("limit", [300, 2400])
@pytest.mark.parametrize("tail", ["", "结束句。"])
def test_long_sentence_does_not_repeat_the_preceding_sentence(limit, tail):
    text = "前一句。" + "长" * (limit * 2 - 1) + "。" + tail
    pieces = split_long_text(text, limit)
    assert "".join(piece.replace("\n", "") for piece in pieces) == text
    assert all(len(piece) <= limit for piece in pieces)
