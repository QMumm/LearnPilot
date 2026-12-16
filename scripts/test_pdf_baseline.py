"""Keep the PDF baseline sensitive to the page defects it is meant to catch."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas

from pdf_baseline import PRIVATE, inspect_pdf


ROOT = Path(__file__).resolve().parents[1]


class PdfBaselineTests(unittest.TestCase):
    def paper(self, pages: list[list[str]]) -> bytes:
        pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
        output = BytesIO()
        document = canvas.Canvas(output, pagesize=A4)
        for number, lines in enumerate(pages, start=1):
            document.setFont("STSong-Light", 11)
            for line, text in enumerate(lines):
                document.drawString(55, A4[1] - 65 - 18 * line, text)
            document.drawCentredString(A4[0] / 2, 32, f"第 {number} 页")
            document.showPage()
        document.save()
        return output.getvalue()

    def inspect(self, pages: list[list[str]]) -> dict:
        return inspect_pdf(self.paper(pages), {"markers": ["FIRST_QUESTION"], "first_marker": "FIRST_QUESTION"})

    def test_title_only_first_page_is_rejected(self) -> None:
        result = self.inspect([["只有标题"], ["FIRST_QUESTION：长题开始"]])
        self.assertFalse(result["checks"]["first_question_on_first_page"])
        self.assertFalse(result["passed"])

    def test_section_heading_left_on_previous_page_is_rejected(self) -> None:
        result = self.inspect([["FIRST_QUESTION", "计算/分析题"], ["第二题题干"]])
        self.assertFalse(result["checks"]["no_orphan_section_heading"])
        self.assertFalse(result["passed"])

    def test_readable_content_with_heading_and_question_on_same_page_passes(self) -> None:
        result = self.inspect([["合成标题", "简答题", "FIRST_QUESTION：请说明理由。"]])
        self.assertTrue(result["passed"], result)

    def test_answer_leak_remains_a_failure(self) -> None:
        result = self.inspect([["FIRST_QUESTION", PRIVATE]])
        self.assertFalse(result["checks"]["answer_isolation"])
        self.assertFalse(result["passed"])

    def test_missing_renderer_fails_before_creating_output(self) -> None:
        with tempfile.TemporaryDirectory(prefix="learnpilot-pdf-cli-test-") as temporary:
            root = Path(temporary)
            output = root / "output"
            result = subprocess.run([sys.executable, str(ROOT / "scripts/pdf_baseline.py"),
                                     "--output-dir", str(output), "--render", "--renderer", str(root / "missing-renderer.exe")],
                                    cwd=ROOT, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
