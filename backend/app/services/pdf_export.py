"""Printable exam-paper PDF export."""

from __future__ import annotations

from html import escape
from io import BytesIO
from functools import lru_cache
import base64
import logging
import os
import re
import threading
from urllib.parse import quote

from ..constants import QUESTION_TYPE_LABELS
from ..db import db_session
from ..models import Exam, Question


FONT_NAME = "STSong-Light"
_MATH = re.compile(r"(\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|(?<![\\$])\$(?!\$)(?:\\.|[^$\n])+?(?<!\\)\$)")
_MATH_LOCK = threading.Lock()


class _MissingMathGlyphError(ValueError):
    pass


class _MissingMathGlyphs(logging.Handler):
    """Observe only this render's glyph loss without filtering normal logs."""

    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.render_thread = threading.get_ident()

    def emit(self, record: logging.LogRecord) -> None:
        if record.thread == self.render_thread:
            message = record.getMessage()
            if "does not have a glyph" in message or "No TeX to Unicode mapping" in message:
                # Abort before Matplotlib can cache a successful parse whose
                # substitute glyph has already changed the formula's meaning.
                raise _MissingMathGlyphError(message)


@lru_cache(maxsize=256)
def _formula_image(expression: str) -> tuple[str, float, float]:
    """Render supported mathtext locally; unsupported commands fail explicitly."""
    if len(expression) > 2000:
        raise ValueError("PDF 公式过长，请拆成多个公式后重试")
    from ..config import DATA_DIR

    os.environ.setdefault("MPLCONFIGDIR", str(DATA_DIR / "matplotlib"))
    try:
        from matplotlib.font_manager import FontProperties
        from matplotlib.mathtext import math_to_image
        from PIL import Image
    except ModuleNotFoundError as exc:
        raise RuntimeError("PDF 数学公式需要安装 matplotlib 依赖") from exc
    output = BytesIO()
    glyphs = _MissingMathGlyphs()
    math_logger = logging.getLogger("matplotlib.mathtext")
    # Mathtext's parser/cache are shared; serialize rendering across requests.
    try:
        with _MATH_LOCK:
            math_logger.addHandler(glyphs)
            try:
                math_to_image(f"${expression}$", output, prop=FontProperties(size=11), dpi=240, format="png")
            finally:
                math_logger.removeHandler(glyphs)
                glyphs.close()
    except _MissingMathGlyphError as exc:
        raise ValueError("PDF 公式包含当前字体不支持的字符；请将中文或特殊字符移到公式外，以免替换符号改变题意") from exc
    except (ValueError, RuntimeError) as exc:
        raise ValueError("PDF 无法排版此数学公式；请使用常见分数、根式、上下标等 LaTeX 写法，或改为文字说明") from exc
    output.seek(0)
    with Image.open(output) as image:
        width, height = image.size
    return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii"), width * 72 / 240, height * 72 / 240


def _rich(text: object, max_width: float = 475, max_height: float = 700) -> str:
    parts = []
    for index, part in enumerate(_MATH.split(str(text or ""))):
        # Only odd split entries matched the complete delimiter pair. An
        # unmatched opening delimiter in ordinary text must remain literal.
        if index % 2 == 0:
            parts.append(_safe(part.replace(r"\$", "$")))
            continue
        display = part.startswith(("$$", "\\["))
        edge = 2 if display or part.startswith("\\(") else 1
        expression = part[edge:-edge].strip()
        source, width, height = _formula_image(expression)
        scale = min(1.0, max_width / max(width, 1))
        if height * scale > max_height:
            raise ValueError("PDF 公式过高，一页无法容纳；请拆成多个公式后重试")
        # Rendering starts at 11pt. Avoid a successful download whose formula
        # has been shrunk below an 8pt equivalent just to fit the paper width.
        if scale < 8 / 11:
            raise ValueError("PDF 公式过长，缩小后难以辨认；请拆成多个公式后重试")
        image = f'<img src="{source}" width="{width * scale:.2f}" height="{height * scale:.2f}" valign="middle"/>'
        parts.append(f"<br/>{image}<br/>" if display else image)
    return "".join(parts)


def _font(pdfmetrics, UnicodeCIDFont) -> str:  # noqa: ANN001
    # STSong-Light is a standard PDF CJK font and avoids depending on a host
    # filesystem font, which keeps downloads reproducible on Windows/Linux.
    if FONT_NAME not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(UnicodeCIDFont(FONT_NAME))
    return FONT_NAME


def _safe(text: object) -> str:
    return escape(str(text or "")).replace("\n", "<br/>")


def _footer(canvas, doc, *, font_name: str, page_width: float, mm) -> None:  # noqa: ANN001
    canvas.saveState()
    canvas.setFont(font_name, 8)
    canvas.setFillColorRGB(0.42, 0.46, 0.52)
    canvas.drawCentredString(page_width / 2, 12 * mm, f"第 {doc.page} 页")
    canvas.restoreState()


def build_exam_pdf(exam_id: str) -> tuple[bytes, str]:
    """Build a question-only printable PDF and return bytes plus filename."""
    try:
        from reportlab.lib.enums import TA_CENTER, TA_LEFT
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        from reportlab.platypus import CondPageBreak, HRFlowable, KeepTogether, Paragraph, SimpleDocTemplate, Spacer
    except ModuleNotFoundError as exc:  # pragma: no cover - dependency guard
        raise RuntimeError("PDF 导出需要安装 reportlab 依赖") from exc

    with db_session() as session:
        exam = session.get(Exam, exam_id)
        if exam is None:
            raise LookupError("试卷不存在")
        if exam.status != "ready":
            raise ValueError("试卷生成完成后才能下载 PDF")
        questions = list(
            session.query(Question)
            .filter(Question.exam_id == exam.id)
            .order_by(Question.ordinal)
        )
        if not questions:
            raise ValueError("试卷还没有题目")
        title = exam.title
        total_points = exam.total_points
        time_limit = exam.time_limit_sec
        instructions = str((exam.config_json or {}).get("instructions") or "").strip()
        preset = str((exam.config_json or {}).get("exam_preset") or "")

    font = _font(pdfmetrics, UnicodeCIDFont)
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "ExamTitle", parent=styles["Title"], fontName=font, fontSize=19,
        leading=26, alignment=TA_CENTER, spaceAfter=5 * mm,
    )
    meta_style = ParagraphStyle(
        "ExamMeta", parent=styles["Normal"], fontName=font, fontSize=9.5,
        leading=14, alignment=TA_CENTER, textColor="#566273", spaceAfter=7 * mm,
    )
    section_style = ParagraphStyle(
        "ExamSection", parent=styles["Heading2"], fontName=font, fontSize=13,
        leading=18, alignment=TA_LEFT, textColor="#1b2a41", spaceBefore=4 * mm,
        spaceAfter=2.5 * mm, keepWithNext=False,
    )
    question_style = ParagraphStyle(
        "ExamQuestion", parent=styles["BodyText"], fontName=font, fontSize=10.5,
        leading=17, autoLeading="max", alignment=TA_LEFT, textColor="#172235", spaceAfter=1.5 * mm,
    )
    option_style = ParagraphStyle(
        "ExamOption", parent=question_style, leftIndent=7 * mm, firstLineIndent=-4 * mm,
        fontSize=10, leading=15, spaceAfter=0.8 * mm,
    )
    note_style = ParagraphStyle(
        "ExamNote", parent=question_style, fontSize=9.5, leading=15,
        textColor="#566273", spaceAfter=4 * mm,
    )

    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4, rightMargin=18 * mm, leftMargin=18 * mm,
        topMargin=17 * mm, bottomMargin=18 * mm, title=title, author="LearnPilot AI",
    )
    # SimpleDocTemplate's frame has 6pt padding on each edge. Leave room for
    # line metrics around an inline image as well as the image itself.
    max_formula_height = doc.height - 12 - 2 * question_style.leading
    story = [
        Paragraph(_safe(title), title_style),
        Paragraph(
            _safe(f"共 {len(questions)} 题 · 满分 {total_points:g} 分 · "
                  f"{'限时 ' + str(round(time_limit / 60)) + ' 分钟' if time_limit else '不限时'}"),
            meta_style,
        ),
    ]
    if instructions:
        story.append(Paragraph(f"说明：{_rich(instructions, max_height=max_formula_height)}", note_style))
    if any(question.type == "multiple" for question in questions):
        story.append(Paragraph("计分规则：多选题全部选对才得分，漏选、多选、错选均为 0 分。", note_style))
    if preset == "gaokao_math_new":
        story.append(Paragraph("模拟模板共 150 分：单选 40 分、多选 18 分、填空 15 分、解答 77 分（6 题均分，每题 77/6 分）。仅为学习模板，不代表官方命题与评分标准。", note_style))

    current_type: str | None = None
    for question in questions:
        section = None
        if question.type != current_type:
            current_type = question.type
            section = Paragraph(_safe(QUESTION_TYPE_LABELS.get(current_type, current_type)), section_style)
        question_parts = [Paragraph(f"{question.ordinal}.（{question.points:g} 分）{_rich(question.stem, max_height=max_formula_height)}", question_style)]
        for option in question.options_json or []:
            key = _safe(option.get("key", ""))
            text = _rich(option.get("text", ""), max_width=440, max_height=max_formula_height)
            question_parts.append(Paragraph(f"{key}. {text}", option_style))
        answer_parts = []
        if question.type in {"short", "calc"}:
            answer_parts.append(Paragraph("作答区", note_style))
            for _ in range(4 if question.type == "calc" else 3):
                answer_parts.append(HRFlowable(width="100%", thickness=0.3, color="#d8dce2", spaceBefore=9 * mm, spaceAfter=1 * mm))
        complete_parts = question_parts + answer_parts
        content_width = doc.width - 12  # The frame's left/right padding.
        block_height = sum(part.wrap(content_width, doc.height)[1] + part.getSpaceBefore() + part.getSpaceAfter() for part in complete_parts)
        if block_height < doc.height * 0.85:
            # Keep the heading in the same group, rather than nesting the
            # question's KeepTogether inside Heading2.keepWithNext's group.
            story.append(KeepTogether(([section] if section else []) + complete_parts))
        else:
            if section:
                first = question_parts[0]
                first_height = first.wrap(content_width, doc.height)[1]
                head_height = min(2 * question_style.leading, first_height)
                # Ask Paragraph for a legal first fragment. Inline images can
                # make two actual lines taller than two nominal leadings.
                while head_height < first_height and not first.split(content_width, head_height):
                    head_height = min(first_height, head_height + question_style.leading)
                heading_height = section.wrap(content_width, doc.height)[1]
                story.append(CondPageBreak(heading_height + section.getSpaceBefore()
                                          + section.getSpaceAfter() + first.getSpaceBefore() + head_height))
                story.append(section)
            # Reserve only the heading and a legal beginning. The long body
            # can then split in the current frame instead of wasting a page.
            story.extend(question_parts)
            if answer_parts:
                # Long material may span pages; keep the answer label and
                # rules together rather than stranding a rule on the next page.
                story.append(KeepTogether(answer_parts))
        story.append(Spacer(1, 2.5 * mm))

    footer = lambda canvas, doc: _footer(  # noqa: E731
        canvas, doc, font_name=font, page_width=A4[0], mm=mm
    )
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    safe_title = "".join(ch for ch in title if ch not in '\\/:*?"<>|').strip()[:60] or "试卷"
    return buffer.getvalue(), f"{safe_title}.pdf"


def content_disposition(filename: str) -> str:
    return f"attachment; filename*=UTF-8''{quote(filename)}"
