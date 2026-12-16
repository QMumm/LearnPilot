"""XLSX parsing — supports both prose sheets and question-bank style rows."""

from __future__ import annotations

from pathlib import Path

from .common import ParsedBlock, ParsedDocument, clean_line
from .limits import DocumentLimitExceeded, TextBudget
from ..config import get_settings


def parse_xlsx(path: Path) -> ParsedDocument:
    from openpyxl import load_workbook

    workbook = load_workbook(str(path), data_only=True, read_only=True)
    blocks: list[ParsedBlock] = []
    settings = get_settings()
    cells_seen = 0
    budget = TextBudget()
    try:
        for sheet in workbook.worksheets:
            if settings.auth_enabled and (sheet.max_row or 0) * (sheet.max_column or 0) > settings.spreadsheet_max_cells:
                raise DocumentLimitExceeded("工作表单元格范围超过服务器上限，请删除空白格式区域或拆分资料")
            # Some exporters omit or understate <dimension>. Trusting it would
            # silently omit later rows/columns. Read actual XML coordinates;
            # blank row gaps must also consume work budget when width is zero.
            sheet.reset_dimensions()
            rows: list[list[str]] = []
            for row in sheet.iter_rows(values_only=True):
                cells_seen += max(1, len(row))
                if settings.auth_enabled and cells_seen > settings.spreadsheet_max_cells:
                    raise DocumentLimitExceeded("工作表单元格数量超过服务器上限，请拆分资料")
                cells = [clean_line(budget.add(str(cell))) if cell is not None else "" for cell in row]
                # Keep leading/interior blanks so question-bank options and
                # answers stay in their original columns. Ignore empty tails.
                while cells and not cells[-1]:
                    cells.pop()
                if cells:
                    rows.append(cells)
            if not rows:
                continue

            header = rows[0]
            looks_like_header = len(header) >= 2 and all(
                len(cell) <= 12 and not cell.endswith(("。", "？", "!", "?")) for cell in header
            )
            body = rows[1:] if looks_like_header and len(rows) > 2 else rows

            if looks_like_header and len(rows) > 2:
                blocks.append(
                    ParsedBlock(
                        text="工作表 " + sheet.title + " 的字段：" + "、".join(header),
                        heading=f"{sheet.title} 字段说明",
                    )
                )

            buffer: list[str] = []
            for cells in body:
                if len(cells) == 1:
                    line = cells[0]
                elif len(cells) == 2:
                    line = f"{cells[0]}：{cells[1]}"
                else:
                    line = " ｜ ".join(cells[0:2]) + (" ｜ " + " / ".join(cells[2:]) if len(cells) > 2 else "")
                buffer.append(line)
                if len("\n".join(buffer)) > 900:
                    blocks.append(ParsedBlock(text="\n".join(buffer), heading=sheet.title))
                    buffer = []
            if buffer:
                blocks.append(ParsedBlock(text="\n".join(buffer), heading=sheet.title))
    finally:
        workbook.close()
    return ParsedDocument(blocks=blocks)
