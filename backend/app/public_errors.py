"""Safe public messages for known historical model-validation diagnostics."""

from __future__ import annotations


_MODEL_OUTPUT_PREFIXES = (
    "模型输出不符合约定格式：",
    "模型输出不符合约定格式:",
)
_AI_GRADING_PREFIX = "AI 评分失败："
MODEL_OUTPUT_PUBLIC_ERROR = "模型输出格式异常，请重试或检查模型设置。"


def public_error_message(error: str | None) -> str:
    """Hide only known diagnostic envelopes, without changing stored errors.

    Older JSON/schema errors contain Pydantic input values, which can include
    reference answers. Match their fixed envelope, never answer keywords;
    provider, quota, source and local validation messages pass through intact.
    """
    message = error or ""
    stripped = message.lstrip()
    if stripped.startswith(_MODEL_OUTPUT_PREFIXES):
        return MODEL_OUTPUT_PUBLIC_ERROR
    if stripped.startswith(_AI_GRADING_PREFIX):
        inner = stripped[len(_AI_GRADING_PREFIX):].lstrip()
        if inner.startswith(_MODEL_OUTPUT_PREFIXES):
            return f"{_AI_GRADING_PREFIX}{MODEL_OUTPUT_PUBLIC_ERROR}"
    return message


def public_feedback(feedback: dict | None) -> dict:
    """Return answer feedback without internal bookkeeping keys or raw schema errors."""
    if not isinstance(feedback, dict):
        return {}
    cleaned = {
        key: value
        for key, value in feedback.items()
        if not str(key).startswith("_")
    }
    if isinstance(cleaned.get("detail"), str):
        cleaned["detail"] = public_error_message(cleaned["detail"])
    return cleaned
