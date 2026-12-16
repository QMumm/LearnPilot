"""Offline OCR. Only bounded page images enter Tesseract, never the uploaded PDF."""

from __future__ import annotations

import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from ..config import get_settings

MAX_PAGE_CHARS = 12_000
MAX_PREVIEW_BYTES = 2 * 1024 * 1024


class OcrError(Exception):
    """Safe message for the learner. Do not expose subprocess diagnostics."""


def page_limit() -> int:
    settings = get_settings()
    return min(settings.ocr_max_pages, settings.document_max_pages)


def parse_tsv(data: bytes) -> dict:
    if not data.startswith(b"level\tpage_num\t"):
        raise OcrError("识别引擎输出异常，请联系管理员检查语言包和 TSV 支持。")
    lines: list[str] = []
    previous = None
    scores = []
    for row in data.decode("utf-8").splitlines()[1:]:
        fields = row.split("\t", 11)
        if fields[0] != "5":
            continue
        word = fields[11].strip()
        if not word:
            continue
        key = fields[1:5]
        if key != previous:
            lines.append("")
            previous = key
        lines[-1] += (" " if lines[-1] else "") + word
        score = float(fields[10])
        scores.append(score if math.isfinite(score) and 0 <= score <= 100 else 0)
    text = re.sub(r"(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])", "", "\n".join(lines))
    if len(text) > MAX_PAGE_CHARS:
        raise OcrError("单页识别文字过多，请拆分或裁剪后重新上传。")
    return {"text": text, "confidence": round(sum(scores) / len(scores)) if scores else None,
            "check_symbols": bool(re.search(r"[0-9=+×÷±∑∫√<>≤≥]", text)),
            "low_confidence": not scores or min(scores) < 70}


def render_page(path: Path, page: int, timeout: float) -> tuple[int, bytes]:
    limit = page_limit()
    result = subprocess.run(
        [sys.executable, "-I", str(Path(__file__).with_name("ocr_render.py")), str(path), str(page), str(limit)],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout,
    )
    if result.returncode == 3:
        raise OcrError(f"识别最多支持 {limit} 页，请拆分 PDF 后上传。")
    if result.returncode or len(result.stdout) < 2 or not page <= result.stdout[0] <= limit:
        raise OcrError("无法生成原页预览，请检查 PDF 是否损坏、加密或过于复杂。")
    if len(result.stdout) > MAX_PREVIEW_BYTES + 1:
        raise OcrError("原页预览过大，请降低扫描分辨率再上传。")
    return result.stdout[0], result.stdout[1:]


def recognize(image: bytes, timeout: float) -> dict:
    try:
        result = subprocess.run(
            ["tesseract", "stdin", "stdout", "-l", "chi_sim+eng", "--dpi", "200", "tsv"],
            input=image, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout,
            env={**os.environ, "OMP_THREAD_LIMIT": "1"},
        )
    except FileNotFoundError as exc:
        raise OcrError("未安装识别引擎，请联系管理员配置 Tesseract。") from exc
    if result.returncode or len(result.stdout) > 2 * 1024 * 1024:
        raise OcrError("文字识别失败，请检查页面或联系管理员检查识别服务。")
    return parse_tsv(result.stdout)


def read_page(path: Path, page: int) -> tuple[int, bytes, dict]:
    start = time.monotonic()
    budget = get_settings().ocr_page_timeout_sec
    try:
        count, image = render_page(path, page, budget)
        draft = recognize(image, max(0.01, budget - (time.monotonic() - start)))
    except subprocess.TimeoutExpired as exc:
        raise OcrError(f"第 {page} 页处理超过 {budget} 秒，请简化页面后重试。") from exc
    draft["elapsed_ms"] = round(1000 * (time.monotonic() - start))
    return count, image, draft
