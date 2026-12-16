"""Regression coverage for imported content and model error privacy."""

import json

import httpx
import pytest

from app.parsers import parse_document, parse_plain_text
from app.parsers.common import ParsedBlock
from app.services.ingest import build_chunks
from app.services.llm import LLMError, LLMRequest
from app.services.llm import deepseek
from app.services.llm.service import extract_json


def test_docx_tables_keep_document_order_and_their_section(tmp_path):
    from docx import Document

    document = Document()
    document.add_heading("第一章 速度", level=1)
    document.add_paragraph("表格前的速度说明。")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "速度公式"
    table.cell(0, 1).text = "v=s/t"
    document.add_paragraph("表格后的单位说明。")
    document.add_heading("第二章 加速度", level=1)
    document.add_paragraph("加速度是速度的变化率。")
    path = tmp_path / "sections.docx"
    document.save(path)

    parsed = parse_document(path, "docx")
    text = parsed.text
    assert text.index("速度说明") < text.index("v=s/t") < text.index("单位说明")
    assert text.index("v=s/t") < text.index("变化率")
    table_block = next(block for block in parsed.blocks if "v=s/t" in block.text)
    assert table_block.heading == "第一章 速度"


def test_short_chunks_from_different_sections_keep_their_headings():
    blocks = [
        ParsedBlock(text="速度是路程与时间之比。", heading="速度"),
        ParsedBlock(text="加速度是速度变化量与时间之比。", heading="加速度"),
    ]
    chunks = build_chunks(blocks, target=700)
    assert chunks == [
        {"heading": "速度", "text": blocks[0].text},
        {"heading": "加速度", "text": blocks[1].text},
    ]


def test_repeated_content_in_different_sections_is_not_deleted():
    body = "两个章节均需保留的适用条件和公式。"
    parsed = parse_plain_text(f"# 第一章\n{body}\n# 第二章\n{body}")
    assert [(block.heading, block.text) for block in parsed.blocks] == [
        ("第一章", body), ("第二章", body),
    ]


def test_xlsx_empty_cells_do_not_shift_question_bank_columns(tmp_path):
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["题干", "选项A", "选项B", "答案"])
    sheet.append(["第一道题", "甲", None, "A"])
    sheet.append(["第二道题", None, "乙", "B"])
    path = tmp_path / "sparse-bank.xlsx"
    workbook.save(path)
    workbook.close()

    text = parse_document(path, "xlsx").text
    # Empty columns must remain visible between separators: a missing option
    # must not turn the answer into an option or shift B into column A.
    assert "第一道题 ｜ 甲 ｜  / A" in text
    assert "第二道题 ｜  ｜ 乙 / B" in text


@pytest.mark.parametrize("content", [
    "保留逗号,}和,]符号",
    '引号\\"后的,}以及反斜杠\\\\,]',
])
def test_json_trailing_comma_repair_preserves_string_content(content):
    raw = json.dumps({"comment": content, "scores": [1, 2]}, ensure_ascii=False)
    malformed = raw[:-2] + ",],}"
    assert extract_json(malformed) == {"comment": content, "scores": [1, 2]}


@pytest.mark.parametrize("url", [
    "https://relay-user:relay-password@relay.invalid:bad/v1?token=private-query",
    "https://relay-user:relay-password@[invalid/v1?token=private-query",
])
def test_provider_error_redacts_secrets_even_in_malformed_urls(monkeypatch, url):
    original_client = httpx.Client

    def respond(_request):
        return httpx.Response(400, json={"error": {"message": f"Upstream failure at {url}"}})

    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(deepseek.httpx, "Client", lambda **kwargs: original_client(transport=transport, **kwargs))
    provider = deepseek.DeepSeekProvider(
        api_key="test-only-key", base_url="https://relay.invalid/v1", max_retries=1,
    )
    with pytest.raises(LLMError) as captured:
        provider.complete(LLMRequest(purpose="test", system="test", user="test"))
    message = str(captured.value)
    assert "relay-password" not in message
    assert "private-query" not in message
    assert "Upstream failure" in message
