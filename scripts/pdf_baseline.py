"""Build synthetic question-only PDFs and check layout without touching user data.

Run with backend/.venv/Scripts/python.exe scripts/pdf_baseline.py.
Add --render to produce page PNGs using pdftoppm (or --renderer PATH).
Bounds and content checks complement, but never replace, visual review.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
PRIVATE = "PRIVATE_PDF_BASELINE_ANSWER"


def _question(kind: str, stem: str, points: float = 5, options: list | None = None) -> dict:
    return {"type": kind, "stem": stem, "points": points, "options_json": options or []}


def _cases(preset_specs) -> list[dict]:
    options = [{"key": key, "text": f"${value}$"} for key, value in zip("ABCD", ("-2", "0", "2", "4"))]
    mixed = [
        _question("single", r"MIXED_BEGIN：设 $f(x)=x^2$，则 $f(2)$ 等于哪一项？", options=options),
        _question("multiple", r"多项选择：比较 $\sqrt{4}$、$2^2$ 与 $\frac{4}{2}$ 的大小。", 6, options),
        _question("truefalse", r"判断命题：若 $x>1$，则 $x^2>x$。", 3),
        _question("fill", r"填空：二次函数的对称轴是＿＿＿＿，$\Delta=b^2-4ac$ 中的判别式记作＿＿＿＿。", 6),
        _question("short", r"保留文本中的不等式 x < y、x > 0 及 A & B；转义价格 \$10 不应当作公式。", 8),
        _question("calc", r"给出求根过程：$$x=\frac{-b+\sqrt{b^2-4ac}}{2a}$$"
                  "\n" + r"可使用 \(a\ne0\) 与 \[\Delta=b^2-4ac\]，请写出必要步骤。MIXED_END", 12),
    ]
    long_question = "LONG_BEGIN\n" + "给定函数的定义域为实数集，请根据已知条件讨论函数的单调性，并说明理由。\n" * 48 + "LONG_STEM_END"
    long_options = [{"key": "A", "text": "长选项开始。\n" + "本项用于检查长段落换页时的文字完整性。\n" * 42 + "LONG_OPTION_END"}]
    long_options.extend({"key": key, "text": f"选项{key}，保留到文末。"} for key in "BCD")
    preset = []
    tall_formula = "x"
    for _ in range(6):
        tall_formula = rf"\dfrac{{{tall_formula}}}{{{tall_formula}}}"
    wide_formula = "+".join(rf"a_{{{number}}}" for number in range(60))
    for spec in preset_specs:
        for _ in range(spec.count):
            number = len(preset) + 1
            stem = f"PRESET_{number}：" + (r"计算 $x^2-2x+1$，写出因式分解过程。" if spec.type == "calc" else r"已知 $x=2$，比较 $x$ 与 $x^2$。")
            if spec.type == "fill":
                stem += "结论为＿＿＿＿。"
            preset.append(_question(spec.type, stem, spec.points, options if spec.type in {"single", "multiple"} else None))
    return [
        {"id": "mixed-math", "title": "中文与数学公式排版验收", "questions": mixed,
         "markers": ["MIXED_BEGIN", "MIXED_END", "x < y", "A & B", "$10"], "first_marker": "MIXED_BEGIN", "min_images": 8},
        {"id": "long-content", "title": "长题干与长选项分页验收",
         "questions": [_question("short", long_question, 10), _question("single", "长选项测试，请完整阅读全部选项。", 5, long_options)],
         "markers": ["LONG_BEGIN", "LONG_STEM_END", "LONG_OPTION_END", "选项D"], "first_marker": "LONG_BEGIN", "min_pages": 2},
        {"id": "gaokao-template", "title": "高考数学练习模板分值验收", "questions": preset,
         "preset": "gaokao_math_new", "markers": ["PRESET_1", "PRESET_20", "150 分", "77/6", "全"], "first_marker": "PRESET_1", "min_images": 20},
        {"id": "unclosed-delimiters", "title": "不完整数学标记保留原文",
         "questions": [_question("short", text) for text in (r"$$x 未闭合，原文应完整保留。", r"\[x 未闭合，原文应完整保留。", r"\(x 未闭合，原文应完整保留。", r"$$x 未闭合，再看 $y$。")],
         "markers": ["$$x", r"\[x", r"\(x"], "first_marker": "$$x"},
        {"id": "unsupported-math", "title": "不支持公式的错误提示",
         "questions": [_question("calc", r"计算 $\unsupportedcommand{x}$。")], "expected_error": True},
        {"id": "missing-math-glyph", "title": "公式缺字时明确拒绝",
         "questions": [_question("calc", r"计算 $\text{正数}+x$。")], "expected_error": True},
        {"id": "formula-too-tall", "title": "超过页面高度的公式",
         "questions": [_question("calc", f"计算 ${tall_formula}$。")], "expected_error": True},
        {"id": "formula-too-wide", "title": "缩放后不可读的长公式",
         "questions": [_question("calc", f"计算 ${wide_formula}$。")], "expected_error": True},
    ]


def inspect_pdf(content: bytes, case: dict) -> dict:
    import pdfplumber

    with pdfplumber.open(BytesIO(content)) as pdf:
        texts = [page.extract_text() or "" for page in pdf.pages]
        text = "\n".join(texts)
        headings = {"单选题", "多选题", "判断题", "填空题", "简答题", "计算/分析题"}
        body_lines = [[line.strip() for line in re.sub(r"第\s*\d+\s*页", "", value).splitlines() if line.strip()] for value in texts]
        objects = [(page, item) for page in pdf.pages for item in [*page.chars, *page.images]]
        checks = {
            "a4_pages": all(abs(page.width - 595.276) < 1 and abs(page.height - 841.89) < 1 for page in pdf.pages),
            "minimum_pages": len(pdf.pages) >= case.get("min_pages", 1),
            "required_text": all(marker in text for marker in case["markers"]),
            "answer_isolation": PRIVATE not in text,
            "first_question_on_first_page": case.get("first_marker", "") in texts[0],
            "no_orphan_section_heading": all(not lines or lines[-1] not in headings for lines in body_lines),
            "formula_images": sum(len(page.images) for page in pdf.pages) >= case.get("min_images", 0),
            "page_numbers": all(f"第 {number} 页" in page_text for number, page_text in enumerate(texts, start=1)),
            "within_page": all(item["x0"] >= -0.5 and item["x1"] <= page.width + 0.5 and item["top"] >= -0.5 and item["bottom"] <= page.height + 0.5 for page, item in objects),
            "nonempty_pages": all(re.sub(r"第\s*\d+\s*页", "", page_text).strip() or page.images or page.lines
                                  for page, page_text in zip(pdf.pages, texts)),
        }
        return {"pages": len(pdf.pages), "images": sum(len(page.images) for page in pdf.pages), "checks": checks, "passed": all(checks.values())}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "logs/pdf-baseline")
    parser.add_argument("--render", action="store_true", help="Render every PDF page to PNG; requires pdftoppm")
    parser.add_argument("--renderer", help="Path to pdftoppm; otherwise resolve it from PATH")
    args = parser.parse_args()
    if args.output_dir.exists():
        parser.error("output directory already exists; choose a new directory to preserve previous reviews")
    renderer = args.renderer or shutil.which("pdftoppm")
    if args.render and (not renderer or not Path(renderer).is_file()):
        parser.error("pdftoppm is required for --render; install Poppler or pass --renderer PATH")

    with tempfile.TemporaryDirectory(prefix="learnpilot-pdf-baseline-") as temporary:
        data = Path(temporary)
        os.environ.update(LEARNPILOT_DATA_DIR=str(data), DATABASE_URL=f"sqlite:///{(data / 'baseline.db').as_posix()}",
                          LLM_PROVIDER="mock", DEEPSEEK_API_KEY="", WORKER_THREADS="0")
        sys.path.insert(0, str(ROOT / "backend"))
        from app.config import Settings, ensure_dirs

        Settings.model_config["env_file"] = None
        from app.db import db_session, get_engine, init_db
        from app.models import Exam, Question, Subject
        from app.services.exam_gen import GAOKAO_MATH_NEW_SPECS
        from app.services.pdf_export import build_exam_pdf

        ensure_dirs()
        args.output_dir.mkdir(parents=True)
        results = []
        try:
            init_db()
            with db_session() as session:
                subject = Subject(name="PDF 合成验收数据")
                session.add(subject)
                session.flush()
                subject_id = subject.id
            for case in _cases(GAOKAO_MATH_NEW_SPECS):
                result = {"id": case["id"], "title": case["title"], "expected_error": bool(case.get("expected_error")), "passed": False}
                try:
                    with db_session() as session:
                        exam = Exam(subject_id=subject_id, title=case["title"], status="ready", time_limit_sec=2700,
                                    question_count=len(case["questions"]), total_points=round(sum(q["points"] for q in case["questions"]), 1),
                                    config_json={"exam_preset": case.get("preset", "custom")})
                        session.add(exam)
                        session.flush()
                        for ordinal, item in enumerate(case["questions"], start=1):
                            session.add(Question(exam_id=exam.id, ordinal=ordinal, **item,
                                                 answer_json={"model_answer": PRIVATE}, explanation=PRIVATE,
                                                 rubric_json=[{"point": PRIVATE, "weight": 1}]))
                        exam_id = exam.id
                    content, _filename = build_exam_pdf(exam_id)
                    if case.get("expected_error"):
                        result["error"] = "Unsupported formula unexpectedly exported"
                    else:
                        output = args.output_dir / f"{case['id']}.pdf"
                        output.write_bytes(content)
                        result.update(inspect_pdf(content, case), pdf=output.name)
                        if args.render:
                            rendered = subprocess.run([str(renderer), "-png", "-r", "110", str(output), str(output.with_suffix(""))],
                                                      capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
                            if rendered.returncode:
                                raise RuntimeError(f"PDF renderer failed: {rendered.stderr[:500]}")
                            result["page_images"] = sorted(path.name for path in args.output_dir.glob(f"{case['id']}-*.png"))
                            if len(result["page_images"]) != result["pages"] or any((args.output_dir / name).stat().st_size == 0 for name in result["page_images"]):
                                raise RuntimeError("PDF renderer did not produce a non-empty image for every page")
                except Exception as exc:
                    result["error"] = str(exc)
                    result["passed"] = bool(case.get("expected_error") and isinstance(exc, ValueError) and "公式" in str(exc))
                results.append(result)
            report = {"generated_at": datetime.now(timezone.utc).isoformat(), "passed": sum(result["passed"] for result in results),
                      "total": len(results), "visual_review_required": True, "visual_status": "pending", "results": results}
            (args.output_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            review = ["# PDF 视觉检查", "", "合成试卷仅用于排版验收，不用于评估命题质量。自动检查不代替逐页视觉检查。", ""]
            for result in results:
                review.extend([f"## {result['id']}", "", f"自动检查：{'通过' if result['passed'] else '未通过'}。", ""])
                for number in range(1, result.get("pages", 0) + 1):
                    review.append(f"- [ ] 第 {number} 页：中文 / 公式可读，无裁切或重叠，题首 / 节标题 / 作答区分页合理")
                conclusion = "不生成 PDF，预期错误已验证" if result["passed"] and result["expected_error"] else "待复核"
                review.extend(["", f"视觉结论：{conclusion}", "", "问题记录：", ""])
            (args.output_dir / "visual-review.md").write_text("\n".join(review), encoding="utf-8")
            print(f"PDF baseline: {report['passed']}/{report['total']} cases passed; {args.output_dir.resolve()}")
            print("Visual review of every rendered page is still required.")
            return 0 if report["passed"] == report["total"] else 1
        finally:
            get_engine().dispose()


if __name__ == "__main__":
    raise SystemExit(main())
