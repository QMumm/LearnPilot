"""Math is drawn as formulas; long questions remain printable and answer-free."""

from io import BytesIO
import logging
import threading

import pdfplumber
import pytest

from app.db import db_session
from app.models import Exam, Question


def _paper(subject_id, **question_fields):
    question_type = question_fields.pop("type", "calc")
    with db_session() as session:
        exam = Exam(subject_id=subject_id, title="数学公式与长题验收", status="ready", question_count=1, total_points=10)
        session.add(exam)
        session.flush()
        session.add(Question(exam_id=exam.id, ordinal=1, points=10, type=question_type,
                             answer_json={"model_answer": "PRIVATE_ANSWER"}, explanation="PRIVATE_EXPLANATION",
                             rubric_json=[{"point": "PRIVATE_RUBRIC", "weight": 1}],
                             **question_fields))
        return exam.id


def test_unclosed_display_prefix_keeps_later_inline_formula(client, subject_id):
    exam_id = _paper(subject_id, stem=r"$$x 未闭合，再看 $y$。")
    try:
        response = client.get(f"/api/exams/{exam_id}/pdf")
        assert response.status_code == 200, response.text
        with pdfplumber.open(BytesIO(response.content)) as pdf:
            text = "\n".join(page.extract_text() or "" for page in pdf.pages)
            assert "$$x 未闭合，再看" in text
            assert sum(len(page.images) for page in pdf.pages) == 1
    finally:
        with db_session() as session:
            session.delete(session.get(Exam, exam_id))


def test_pdf_embeds_latex_formula_image_and_answer_space(client, subject_id):
    exam_id = _paper(subject_id, stem=r"计算 $\frac{-b+\sqrt{b^2-4ac}}{2a}$，并写出步骤。")
    try:
        response = client.get(f"/api/exams/{exam_id}/pdf")
        assert response.status_code == 200, response.text
        with pdfplumber.open(BytesIO(response.content)) as pdf:
            text = "\n".join(page.extract_text() or "" for page in pdf.pages)
            assert sum(len(page.images) for page in pdf.pages) >= 1
            assert "作答区" in text
            assert "10 分" in text
            assert "\\frac" not in text and "PRIVATE_" not in text
    finally:
        with db_session() as session:
            session.delete(session.get(Exam, exam_id))


def test_unsupported_pdf_math_has_an_explicit_error(client, subject_id):
    exam_id = _paper(subject_id, stem=r"计算 $\unsupportedcommand{x}$ 并写出步骤。")
    try:
        response = client.get(f"/api/exams/{exam_id}/pdf")
        assert response.status_code == 409
        assert "数学公式" in response.json()["detail"]
    finally:
        with db_session() as session:
            session.delete(session.get(Exam, exam_id))


def test_question_taller_than_a_page_can_split_without_losing_its_tail(client, subject_id):
    exam_id = _paper(subject_id, stem="长材料开始。\n" + "给定函数的定义域为实数集，请根据条件讨论单调性。\n" * 100 + "LONG_QUESTION_TAIL")
    try:
        response = client.get(f"/api/exams/{exam_id}/pdf")
        assert response.status_code == 200, response.text
        with pdfplumber.open(BytesIO(response.content)) as pdf:
            text = "\n".join(page.extract_text() or "" for page in pdf.pages)
            assert len(pdf.pages) >= 3
            assert "长材料开始" in (pdf.pages[0].extract_text() or "")
            assert "LONG_QUESTION_TAIL" in text
            assert "作答区" in text
            assert "PRIVATE_" not in text
    finally:
        with db_session() as session:
            session.delete(session.get(Exam, exam_id))


def _nested_fraction(levels):
    expression = "x"
    for _ in range(levels):
        expression = r"\dfrac{" + expression + "}{" + expression + "}"
    return expression


@pytest.mark.parametrize("expression", [
    pytest.param(_nested_fraction(6), id="taller-than-a-page"),
    pytest.param("+".join(f"a_{{{number}}}" for number in range(1, 61)), id="unreadably-wide"),
])
def test_oversized_supported_formula_has_actionable_error(client, subject_id, expression):
    # Both are valid mathtext and below the existing 2,000-character cap.
    # A PDF download must not fail with LayoutError or silently shrink to 2pt.
    exam_id = _paper(subject_id, stem="计算下式：$$" + expression + "$$")
    try:
        response = client.get(f"/api/exams/{exam_id}/pdf")
        assert response.status_code == 409
        assert "公式" in response.json()["detail"]
        assert "拆" in response.json()["detail"]
        assert "PRIVATE_" not in response.text
    finally:
        with db_session() as session:
            session.delete(session.get(Exam, exam_id))


def test_tall_formula_stays_between_surrounding_lines_and_inside_page(client, subject_id):
    exam_id = _paper(subject_id, stem="FORMULA_BEFORE\n$$" + _nested_fraction(5) + "$$\nFORMULA_AFTER")
    try:
        response = client.get(f"/api/exams/{exam_id}/pdf")
        assert response.status_code == 200, response.text
        with pdfplumber.open(BytesIO(response.content)) as pdf:
            assert "FORMULA_BEFORE" in (pdf.pages[0].extract_text() or "")
            images = [(page, image) for page in pdf.pages for image in page.images]
            assert len(images) == 1
            page, image = images[0]
            words = page.extract_words()
            before = next(word for word in words if "FORMULA_BEFORE" in word["text"])
            after = next(word for word in words if "FORMULA_AFTER" in word["text"])
            assert before["bottom"] <= image["top"] + 1
            assert image["bottom"] <= after["top"] + 1
            assert image["x0"] >= 18 * 72 / 25.4
            assert image["x1"] <= page.width - 18 * 72 / 25.4
            assert image["top"] >= 17 * 72 / 25.4
            assert image["bottom"] <= page.height - 18 * 72 / 25.4
            assert "PRIVATE_" not in "\n".join(page.extract_text() or "" for page in pdf.pages)
    finally:
        with db_session() as session:
            session.delete(session.get(Exam, exam_id))


@pytest.mark.parametrize("stem", ["$$x", r"\[x", r"\(x"])
def test_unclosed_formula_delimiters_remain_literal_text(client, subject_id, stem):
    exam_id = _paper(subject_id, stem=stem)
    try:
        response = client.get(f"/api/exams/{exam_id}/pdf")
        assert response.status_code == 200, response.text
        with pdfplumber.open(BytesIO(response.content)) as pdf:
            text = "\n".join(page.extract_text() or "" for page in pdf.pages)
            assert stem in text
            assert not any(page.images for page in pdf.pages)
            assert "PRIVATE_" not in text
    finally:
        with db_session() as session:
            session.delete(session.get(Exam, exam_id))


def test_long_options_and_literal_markup_preserve_all_text_without_answers(client, subject_id):
    option = "请判断条件 x < 2 与 y > 1 是否同时成立，符号 & 仍按文字展示。\n"
    exam_id = _paper(subject_id, type="single",
                     stem=r"文本转义：<b>中文原文</b>，价格 \$25；比较 a < b & c > d。",
                     options_json=[{"key": "A", "text": option * 70 + "LONG_OPTION_A_TAIL"},
                                   {"key": "B", "text": r"选项公式 $\frac{1}{2}$，结束 LONG_OPTION_B_TAIL"}])
    try:
        with db_session() as session:
            exam = session.get(Exam, exam_id)
            exam.title = "中文与<标签>&符号"
            exam.config_json = {"instructions": "保留 <说明> & 原文，不能作为 HTML 执行。"}
        response = client.get(f"/api/exams/{exam_id}/pdf")
        assert response.status_code == 200, response.text
        with pdfplumber.open(BytesIO(response.content)) as pdf:
            text = "\n".join(page.extract_text() or "" for page in pdf.pages)
            assert len(pdf.pages) >= 2
            for literal in ("中文与<标签>&符号", "保留 <说明> & 原文", "<b>中文原文</b>", "$25",
                            "a < b & c > d", "LONG_OPTION_A_TAIL", "LONG_OPTION_B_TAIL"):
                assert literal in text, literal
            assert text.count("请判断条件") == 70
            assert "PRIVATE_" not in text
            assert r"\frac" not in text
            for page in pdf.pages:
                assert f"第 {page.page_number} 页" in (page.extract_text() or "")
    finally:
        with db_session() as session:
            session.delete(session.get(Exam, exam_id))


@pytest.mark.parametrize("expression", [r"\text{正数}+x", "\\text{🧠}+x"])
def test_missing_formula_glyphs_are_rejected_instead_of_substituted(client, subject_id, expression):
    exam_id = _paper(subject_id, stem="$" + expression + "$")
    logger = logging.getLogger("matplotlib.mathtext")
    handlers = list(logger.handlers)
    try:
        # A rejected render must not poison either the image cache or logging.
        for _ in range(2):
            response = client.get(f"/api/exams/{exam_id}/pdf")
            assert response.status_code == 409
            assert "字符" in response.json()["detail"]
            assert "公式外" in response.json()["detail"]
            assert "PRIVATE_" not in response.text
            assert logger.handlers == handlers
    finally:
        with db_session() as session:
            session.delete(session.get(Exam, exam_id))


def test_formula_glyph_check_ignores_other_threads_and_preserves_logs(client, subject_id, monkeypatch, caplog):
    from matplotlib import mathtext

    logger = logging.getLogger("matplotlib.mathtext")
    handlers = list(logger.handlers)
    render = mathtext.math_to_image

    def render_with_unrelated_warning(*args, **kwargs):
        # A concurrent, unrelated Matplotlib caller must keep its own warning
        # without making this readable formula fail its PDF download.
        worker = threading.Thread(target=lambda: logger.warning(
            "OTHER_THREAD: Font 'rm' does not have a glyph, substituting with a dummy symbol."))
        worker.start()
        worker.join(timeout=5)
        assert not worker.is_alive()
        return render(*args, **kwargs)

    monkeypatch.setattr(mathtext, "math_to_image", render_with_unrelated_warning)
    exam_id = _paper(subject_id, stem=r"中文放在公式外：$\text{plain}+x_1+73$。")
    try:
        with caplog.at_level(logging.WARNING, logger="matplotlib.mathtext"):
            response = client.get(f"/api/exams/{exam_id}/pdf")
        assert response.status_code == 200, response.text
        assert any("OTHER_THREAD" in record.getMessage() for record in caplog.records)
        assert logger.handlers == handlers
        with pdfplumber.open(BytesIO(response.content)) as pdf:
            assert sum(len(page.images) for page in pdf.pages) == 1
            assert "中文放在公式外" in (pdf.pages[0].extract_text() or "")
    finally:
        with db_session() as session:
            session.delete(session.get(Exam, exam_id))


def test_mixed_paper_does_not_leave_a_section_heading_alone_at_page_end(client, subject_id):
    options = [{"key": key, "text": f"${value}$"} for key, value in zip("ABCD", ("-2", "0", "2", "4"))]
    cases = [
        ("single", r"MIXED_BEGIN：设 $f(x)=x^2$，则 $f(2)$ 等于哪一项？", options),
        ("multiple", r"多项选择：比较 $\sqrt{4}$、$2^2$ 与 $\frac{4}{2}$ 的大小。", options),
        ("truefalse", r"判断命题：若 $x>1$，则 $x^2>x$。", []),
        ("fill", r"填空：二次函数的对称轴是＿＿＿＿，$\Delta=b^2-4ac$ 中的判别式记作＿＿＿＿。", []),
        ("short", r"保留文本中的不等式 x < y、x > 0 及 A & B；转义价格 \$10 不应当作公式。", []),
        ("calc", r"给出求根过程：$$x=\frac{-b+\sqrt{b^2-4ac}}{2a}$$"
                 "\n" + r"可使用 \(a\ne0\) 与 \[\Delta=b^2-4ac\]，请写出必要步骤。MIXED_END", []),
    ]
    with db_session() as session:
        exam = Exam(subject_id=subject_id, title="中文与数学公式排版验收", status="ready",
                    question_count=len(cases), total_points=40, time_limit_sec=2700)
        session.add(exam)
        session.flush()
        exam_id = exam.id
        for ordinal, (kind, stem, choices) in enumerate(cases, start=1):
            session.add(Question(exam_id=exam_id, ordinal=ordinal, type=kind, stem=stem,
                                 options_json=choices, points=5, answer_json={"value": "PRIVATE_ANSWER"}))
    try:
        response = client.get(f"/api/exams/{exam_id}/pdf")
        assert response.status_code == 200, response.text
        headings = {"单选题", "多选题", "判断题", "填空题", "简答题", "计算/分析题"}
        with pdfplumber.open(BytesIO(response.content)) as pdf:
            assert len(pdf.pages) > 1
            for page in pdf.pages:
                lines = [line.strip() for line in (page.extract_text() or "").splitlines()
                         if line.strip() and line.strip() != f"第 {page.page_number} 页"]
                assert lines[-1] not in headings, f"Orphan section on page {page.page_number}: {lines[-1]}"
            assert "MIXED_BEGIN" in (pdf.pages[0].extract_text() or "")
            assert "MIXED_END" in "\n".join(page.extract_text() or "" for page in pdf.pages)
    finally:
        with db_session() as session:
            session.delete(session.get(Exam, exam_id))


def test_short_calculation_answer_lines_stay_with_the_question(client, subject_id):
    from app.services.exam_gen import GAOKAO_MATH_NEW_SPECS

    options = [{"key": key, "text": f"${value}$"} for key, value in zip("ABCD", ("-2", "0", "2", "4"))]
    with db_session() as session:
        exam = Exam(subject_id=subject_id, title="高考数学练习模板分值验收", status="ready", question_count=20,
                    total_points=150, time_limit_sec=2700, config_json={"exam_preset": "gaokao_math_new"})
        session.add(exam)
        session.flush()
        exam_id = exam.id
        ordinal = 0
        for spec in GAOKAO_MATH_NEW_SPECS:
            for _ in range(spec.count):
                ordinal += 1
                stem = f"PRESET_{ordinal}：" + (r"计算 $x^2-2x+1$，写出因式分解过程。" if spec.type == "calc" else r"已知 $x=2$，比较 $x$ 与 $x^2$。")
                if spec.type == "fill":
                    stem += "结论为＿＿＿＿。"
                session.add(Question(exam_id=exam_id, ordinal=ordinal, type=spec.type, points=spec.points,
                                     stem=stem, options_json=options if spec.type in {"single", "multiple"} else []))
    try:
        response = client.get(f"/api/exams/{exam_id}/pdf")
        assert response.status_code == 200, response.text
        with pdfplumber.open(BytesIO(response.content)) as pdf:
            assert len(pdf.pages) > 1
            for ordinal in range(15, 21):
                marker = f"PRESET_{ordinal}"
                page = next(page for page in pdf.pages if marker in (page.extract_text() or ""))
                words = page.extract_words()
                top = next(word["top"] for word in words if marker in word["text"])
                following = [word["top"] for word in words if "PRESET_" in word["text"] and word["top"] > top + 1]
                bottom = min(following) if following else page.height
                rules = [line for line in page.lines if top < line["top"] < bottom]
                assert len(rules) == 4, f"Answer area split for question {ordinal}: {len(rules)} rules on its page"
    finally:
        with db_session() as session:
            session.delete(session.get(Exam, exam_id))
