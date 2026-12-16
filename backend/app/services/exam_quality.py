"""Whole-paper model review with complete, validated question coverage."""

from __future__ import annotations

import json

from pydantic import model_validator

from ..prompting import load_prompt
from .llm.base import LLMError
from .llm.contracts import ExamQualityReview


# A conservative local guard, not a claim about a provider's token window.
# Leave room for the JSON repair hint appended by LLMService (at most 600
# characters of validation errors plus its fixed instruction).
MAX_QUALITY_INPUT_CHARS = 60_000
_SCHEMA_REPAIR_RESERVE_CHARS = 800


class QualityInputTooLarge(LLMError):
    """A local input limit, with a message safe to display to the learner."""


def check_quality_input_budget(*parts: str) -> None:
    """Reject oversized complete inputs without dropping any question data."""
    if sum(len(part) for part in parts) + _SCHEMA_REPAIR_RESERVE_CHARS > MAX_QUALITY_INPUT_CHARS:
        raise QualityInputTooLarge("整卷质量检查输入过长，请减少题量或缩短题面与答案后重试；未截断任何题目")


def review_exam_quality(service, questions: list[dict], context: str) -> list[dict]:  # noqa: ANN001
    """Review one complete paper; raise LLMError if the review cannot validate.

    Call after all question batches are assembled, using their exact source
    context. The caller decides whether and how to replace reported questions.
    A valid empty issue list means the reviewer reported no issues; it does not
    certify semantic correctness. Questions and source context are not mutated.
    """
    if not questions:
        raise LLMError("没有可供整卷审查的题目")
    question_count = len(questions)
    render_values = {
        "question_count": question_count,
        "last_question_index": question_count - 1,
        "questions": json.dumps([
            {**question, "question_index": index} for index, question in enumerate(questions)
        ], ensure_ascii=False),
        "context": context,
    }
    prompt = load_prompt("review_exam")
    check_quality_input_budget(*prompt.render_parts(**render_values))

    class CompleteExamQualityReview(ExamQualityReview):
        @model_validator(mode="after")
        def _complete_coverage(self):
            indices = self.checked_question_indices
            if len(indices) != question_count or set(indices) != set(range(question_count)):
                raise ValueError(f"checked_question_indices 必须不重复地完整覆盖 0 至 {question_count - 1}")
            if any(issue.question_index >= question_count for issue in self.issues):
                raise ValueError(f"审查问题 question_index 必须在 0 至 {question_count - 1} 之间")
            return self

    result = service.generate(
        prompt_key="review_exam",
        schema=CompleteExamQualityReview,
        purpose="review_exam",
        max_tokens=4096,
        retries=1,
        **render_values,
    )
    return [issue.model_dump() for issue in result.issues]
