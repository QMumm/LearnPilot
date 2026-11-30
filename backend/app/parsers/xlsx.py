"""XLSX parsing — supports both prose sheets and question-bank style rows."""

from __future__ import annotations

from pathlib import Path

from .common import ParsedBlock, ParsedDocument, clean_line


def parse_xlsx(path: Path) -> ParsedDocument:
    from openpyxl import load_workbook

    workbook = load_workbook(str(path), data_only=True, read_only=True)
    blocks: list[ParsedBlock] = []

    for sheet in workbook.worksheets:
        rows: list[list[str]] = []
        for row in sheet.iter_rows(values_only=True):
            cells = [clean_line(str(cell)) if cell is not None else "" for cell in row]
            cells = [cell for cell in cells if cell]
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

    workbook.close()
    return ParsedDocument(blocks=blocks)
