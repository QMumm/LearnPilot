"""Normalise generated questions and describe structural rejections safely."""

from __future__ import annotations

import math
import re
from typing import Any

from ..constants import SUBJECTIVE_TYPES
from .llm.contracts import GeneratedQuestion
from .textutil import truncate

_OPTION_KEYS = ["A", "B", "C", "D", "E", "F"]

# Keep codes stable for batch counters and quality reports. Reasons contain
# no generated answer, question text, knowledge-point name, or source quote.
REJECTION_REASONS = {
    "type_mismatch": "返回题型与要求的题型不一致",
    "stem_too_short": "题干不足六个字符",
    "option_count_invalid": "选择题必须提供四个非空选项",
    "option_keys_duplicate": "选择题选项标识重复",
    "option_texts_duplicate": "选择题选项内容重复",
    "option_texts_truncated_duplicate": "选择题选项截断后内容重复",
    "single_answer_invalid": "单选答案未对应有效选项",
    "multiple_answer_invalid": "多选答案结构无效或含有无效选项",
    "multiple_answer_count_invalid": "多选答案必须包含至少两个且非全部选项",
    "truefalse_answer_invalid": "判断题答案不是明确的布尔值",
    "fill_answer_invalid": "填空答案必须包含非空的文本或数值候选数组",
    "fill_blank_count_mismatch": "填空答案数量与题干可见空位不一致",
    "subjective_key_points_invalid": "主观题评分要点必须是字符串数组",
    "subjective_answer_missing": "主观题缺少参考答案和评分要点",
    "rubric_weight_invalid": "评分细则权重必须是有限数值",
    "knowledge_point_unknown": "题目引用了当前范围外的知识点",
    "source_index_invalid": "原文引用序号超出当前可见资料范围",
    "source_evidence_missing": "题目缺少有效原文序号或至少六个字符的引用",
    "source_quote_mismatch": "引用内容未出现在所指原文中",
}


def normalise_question(
    question: GeneratedQuestion,
    *,
    points: float,
    difficulty: int,
    kp_lookup: dict[str, str],
    fallback_kp_ids: list[str],
    expected_type: str,
    chunk_ids: list[str],
    source_chunks: list[dict] | None = None,
    require_evidence: bool = False,
    rejections: list[dict] | None = None,
    question_index: int = 0,
) -> dict[str, Any] | None:
    """Return the existing persisted shape, or record its first rejection.

    ``question_index`` is supplied by the caller and is copied unchanged.
    Omitting ``rejections`` preserves the original dict-or-None interface.
    """
    def reject(code: str) -> None:
        if rejections is not None:
            rejections.append({
                "code": code, "reason": REJECTION_REASONS[code],
                "question_index": question_index,
            })
        return None

    if question.type != expected_type:
        return reject("type_mismatch")
    qtype = expected_type
    stem = (question.stem or "").strip()
    if len(stem) < 6:
        return reject("stem_too_short")

    options: list[dict] = []
    answer = dict(question.answer or {})

    if qtype in {"single", "multiple"}:
        raw_options = [opt for opt in question.options if (opt.text or "").strip()]
        if len(raw_options) != 4:
            return reject("option_count_invalid")
        if len({opt.key.strip().upper() for opt in raw_options}) != 4:
            return reject("option_keys_duplicate")
        if len({re.sub(r"\s+", "", opt.text).casefold() for opt in raw_options}) != 4:
            return reject("option_texts_duplicate")
        for index, opt in enumerate(raw_options):
            options.append({"key": _OPTION_KEYS[index], "text": truncate(opt.text.strip(), 200)})
        if len({opt["text"].casefold() for opt in options}) != 4:
            return reject("option_texts_truncated_duplicate")
        keys = [opt["key"] for opt in options]

        original_keys = {opt.key.strip().upper(): index for index, opt in enumerate(raw_options)}
        if qtype == "single":
            value = str(answer.get("value") or "").strip().upper()
            target_index = original_keys.get(value)
            if target_index is None or target_index >= len(keys):
                return reject("single_answer_invalid")
            answer = {"value": keys[target_index]}
        else:
            raw_values = answer.get("values") or answer.get("value") or []
            if isinstance(raw_values, str):
                raw_values = [raw_values]
            if not isinstance(raw_values, (list, tuple)):
                return reject("multiple_answer_invalid")
            mapped = []
            for value in raw_values:
                index = original_keys.get(str(value).strip().upper())
                if index is not None and index < len(keys) and keys[index] not in mapped:
                    mapped.append(keys[index])
                elif index is None:
                    return reject("multiple_answer_invalid")
            if len(mapped) < 2 or len(mapped) == len(keys):
                return reject("multiple_answer_count_invalid")
            answer = {"values": sorted(mapped)}

    elif qtype == "truefalse":
        value = answer.get("value", answer.get("answer"))
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered not in {"true", "t", "正确", "对", "是", "1", "false", "f", "错误", "错", "否", "0"}:
                return reject("truefalse_answer_invalid")
            value = lowered in {"true", "t", "正确", "对", "是", "1"}
        if not isinstance(value, bool):
            return reject("truefalse_answer_invalid")
        options = [{"key": "T", "text": "正确"}, {"key": "F", "text": "错误"}]
        answer = {"value": value}

    elif qtype == "fill":
        blanks_raw = answer.get("blanks") or answer.get("values") or []
        if isinstance(blanks_raw, str):
            blanks_raw = [[blanks_raw]]
        if not isinstance(blanks_raw, (list, tuple)):
            return reject("fill_answer_invalid")
        blanks: list[list[str]] = []
        for blank in blanks_raw:
            if isinstance(blank, str):
                candidates = [blank]
            elif isinstance(blank, (list, tuple)):
                if any(
                    not isinstance(item, (str, int, float))
                    or isinstance(item, bool)
                    or (isinstance(item, float) and not math.isfinite(item))
                    for item in blank
                ):
                    return reject("fill_answer_invalid")
                candidates = [str(item) for item in blank if str(item).strip()]
            else:
                return reject("fill_answer_invalid")
            candidates = [candidate.strip() for candidate in candidates if candidate.strip()]
            if not candidates:
                return reject("fill_answer_invalid")
            blanks.append(candidates[:4])
        # Match the answer editor's actual visible underscore groups.
        if not blanks or len(re.findall(r"[＿_]{2,}", truncate(stem, 1200))) != len(blanks):
            return reject("fill_blank_count_mismatch")
        answer = {"blanks": blanks}
        options = []

    else:  # short / calc
        model_answer = str(answer.get("model_answer") or answer.get("value") or "").strip()
        key_points_raw = answer.get("key_points")
        if key_points_raw is None:
            key_points_raw = []
        if not isinstance(key_points_raw, (list, tuple)) or any(
            not isinstance(point, str) for point in key_points_raw
        ):
            return reject("subjective_key_points_invalid")
        key_points = [truncate(point, 80) for point in key_points_raw if point.strip()][:5]
        if not model_answer and not key_points:
            return reject("subjective_answer_missing")
        if not key_points:
            key_points = [truncate(model_answer, 40)]
        answer = {"model_answer": model_answer or "；".join(key_points), "key_points": key_points}
        options = []

    rubric = []
    for item in question.rubric:
        if not str(item.point).strip():
            continue
        weight = float(item.weight or 1.0)
        if not math.isfinite(weight):
            return reject("rubric_weight_invalid")
        rubric.append({
            "point": truncate(str(item.point), 80),
            "weight": max(0.05, weight),
            "keywords": [str(keyword) for keyword in (item.keywords or [])][:5],
        })
    if qtype in SUBJECTIVE_TYPES and not rubric:
        key_points = answer["key_points"]
        rubric = [
            {"point": point, "weight": round(1.0 / len(key_points), 2), "keywords": []}
            for point in key_points
        ]
    if rubric:
        total_weight = sum(item["weight"] for item in rubric) or 1.0
        if not math.isfinite(total_weight):
            return reject("rubric_weight_invalid")
        for item in rubric:
            item["weight"] = round(item["weight"] / total_weight, 3)

    kp_ids: list[str] = []
    for name in question.kp_names or []:
        kp_id = kp_lookup.get(str(name).strip())
        if require_evidence and kp_id is None:
            return reject("knowledge_point_unknown")
        if kp_id and kp_id not in kp_ids:
            kp_ids.append(kp_id)
    if not kp_ids:
        kp_ids = fallback_kp_ids[:2]

    explanation = (question.explanation or "").strip()
    if not explanation:
        explanation = "见参考答案。"

    citations = list(chunk_ids)
    if source_chunks is not None and question.source_indices:
        if any(index < 0 or index >= len(source_chunks) or index >= len(chunk_ids) for index in question.source_indices):
            return reject("source_index_invalid")
        citations = [chunk_ids[index] for index in dict.fromkeys(question.source_indices)]
    if require_evidence:
        quote = question.source_quote.strip()
        if not source_chunks or not question.source_indices or len(quote) < 6:
            return reject("source_evidence_missing")
        if not any(quote in source_chunks[index]["text"] for index in question.source_indices):
            return reject("source_quote_mismatch")

    return {
        "type": qtype,
        "stem": truncate(stem, 1200),
        "options": options,
        "answer": answer,
        "explanation": truncate(explanation, 900),
        "rubric": rubric,
        "difficulty": max(1, min(5, int(difficulty or 3))),
        "points": float(points),
        "kp_ids": kp_ids,
        "source_chunk_ids": citations,
    }
