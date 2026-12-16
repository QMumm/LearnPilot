"""Review every subjective scoring requirement against its question stem.

The 160-criterion limit is a conservative local cost bound, not a provider
context-window claim. Never skip requirements to make a paper fit that bound.
"""

from __future__ import annotations

import json

from pydantic import model_validator

from ..prompting import load_prompt
from .llm.contracts import RubricScopeReview


MAX_SCOPE_CRITERIA = 160
SCOPE_BATCH_SIZE = 16
MAX_SCOPE_OUTPUT_CHARS = 4096


def _criteria(questions: list[dict]) -> list[dict]:
    criteria: list[dict] = []
    for question_index, question in enumerate(questions):
        if question.get("type") not in {"short", "calc"}:
            continue
        by_text: dict[str, dict] = {}

        def add(text, source: str) -> None:  # noqa: ANN001
            if not isinstance(text, str) or not text.strip():
                return
            text = text.strip()
            if text in by_text:
                by_text[text]["source"].append(source)
                return
            item = {"criterion_id": len(criteria), "question_index": question_index,
                    "text": text, "source": [source]}
            by_text[text] = item
            criteria.append(item)

        for rubric_index, point in enumerate(question.get("rubric") or []):
            add(point.get("point"), f"rubric[{rubric_index}].point")
            for keyword_index, keyword in enumerate(point.get("keywords") or []):
                add(keyword, f"rubric[{rubric_index}].keywords[{keyword_index}]")
        for point_index, point in enumerate((question.get("answer") or {}).get("key_points") or []):
            add(point, f"answer.key_points[{point_index}]")
    return criteria


def _batch_schema(criteria: list[dict], stems: dict[int, str]) -> type[RubricScopeReview]:
    by_id = {item["criterion_id"]: item for item in criteria}

    class CompleteRubricScopeReview(RubricScopeReview):
        @model_validator(mode="after")
        def _complete_evidence(self):
            ids = [item.criterion_id for item in self.decisions]
            if len(ids) != len(by_id) or set(ids) != set(by_id):
                raise ValueError("decisions 必须不重复地完整覆盖本批 criterion_id")
            for decision in self.decisions:
                criterion = by_id[decision.criterion_id]
                stem = stems[criterion["question_index"]]
                if decision.stem_quote and decision.stem_quote not in stem:
                    raise ValueError("stem_quote 必须是对应题干的逐字子串")
                if any(quote not in criterion["text"] for quote in decision.extra_quotes):
                    raise ValueError("extra_quotes 必须是该项 text 的逐字子串")
            if len(json.dumps(self.model_dump(), ensure_ascii=False, separators=(",", ":"))) > MAX_SCOPE_OUTPUT_CHARS:
                raise ValueError("逐项评分审查 JSON 超过 4096 字符，请缩短引用和原因但保留全部项目")
            return self

    return CompleteRubricScopeReview


def review_rubric_scope(service, questions: list[dict]) -> list[dict]:  # noqa: ANN001
    """Return rubric_scope issues after complete, evidence-checked coverage.

    Objective questions incur no call. Subjective requirements are deduplicated
    only within the same question, preserving all original field locations.
    Valid evidence structure still does not certify a model's semantic verdict.
    """
    from .exam_quality import QualityInputTooLarge, check_quality_input_budget

    criteria = _criteria(questions)
    if not criteria:
        return []
    if len(criteria) > MAX_SCOPE_CRITERIA:
        raise QualityInputTooLarge("评分范围逐项检查最多支持 160 个得分要求，请减少题量或精简评分标准后重试；未丢弃任何要求")
    stems = {index: question.get("stem") or "" for index, question in enumerate(questions)}
    prompt = load_prompt("review_rubric_scope")
    batches: list[tuple[list[dict], dict]] = []
    for start in range(0, len(criteria), SCOPE_BATCH_SIZE):
        batch = criteria[start : start + SCOPE_BATCH_SIZE]
        question_indices = sorted({item["question_index"] for item in batch})
        render_values = {
            "questions": json.dumps([
                {"question_index": index, "stem": stems[index]} for index in question_indices
            ], ensure_ascii=False),
            "criteria": json.dumps(batch, ensure_ascii=False),
        }
        # Validate every batch before making the first request, so a later
        # oversized item cannot leave a partly checked paper looking complete.
        check_quality_input_budget(*prompt.render_parts(**render_values))
        batches.append((batch, render_values))

    reasons: dict[int, list[str]] = {}
    for batch, render_values in batches:
        result = service.generate(
            prompt_key="review_rubric_scope", purpose="review_rubric_scope",
            schema=_batch_schema(batch, stems), max_tokens=4096, retries=1,
            **render_values,
        )
        by_id = {item["criterion_id"]: item for item in batch}
        for decision in result.decisions:
            if decision.scope == "required":
                continue
            criterion = by_id[decision.criterion_id]
            sources = "、".join(criterion["source"])
            quotes = "；".join(decision.extra_quotes)
            reasons.setdefault(criterion["question_index"], []).append(
                f"{sources} 额外要求「{quotes}」：{decision.reason}"
            )
    return [
        {"question_index": question_index, "kind": "rubric_scope", "reason": "；".join(reasons[question_index])}
        for question_index in sorted(reasons)
    ]
