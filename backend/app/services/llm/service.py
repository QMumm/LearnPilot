"""LLM orchestration: prompt rendering, provider call, JSON repair, validation."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from ...db import db_session
from ...models import AiCall
from ...prompting import load_prompt
from ..settings_service import RuntimeLLMSettings, load_runtime_llm
from .base import LLMError, LLMOutputError, LLMProvider, LLMRequest
from .budget import new_deadline
from .deepseek import DeepSeekProvider
from .mock import MockProvider

TModel = TypeVar("TModel", bound=BaseModel)

# Independent of the HTTP envelope limit: injected/offline providers also pass
# this boundary, and a small response can still contain pathological JSON.
MAX_JSON_TEXT_CHARS = 4 * 1024 * 1024
MAX_JSON_DEPTH = 64
MAX_JSON_CANDIDATES = 64


def _check_text_size(text: str) -> None:
    if len(text) > MAX_JSON_TEXT_CHARS:
        raise ValueError("模型 JSON 文字量超过安全上限")


def _repair_trailing_commas(text: str) -> str:
    """Check depth and repair commas in linear time, respecting JSON strings."""
    _check_text_size(text)
    in_string = False
    escaped = False
    depth = 0
    removals: list[int] = []
    for index, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            if depth > MAX_JSON_DEPTH:
                raise ValueError("模型 JSON 嵌套深度超过安全上限")
        elif char in "]}":
            depth = max(0, depth - 1)
        elif char == ",":
            following = index + 1
            while following < len(text) and text[following] in " \t\r\n":
                following += 1
            if following < len(text) and text[following] in "]}":
                removals.append(index)
    if not removals:
        return text
    pieces: list[str] = []
    start = 0
    for index in removals:
        pieces.append(text[start:index])
        start = index + 1
    pieces.append(text[start:])
    return "".join(pieces)


def _try_loads(text: str) -> tuple[bool, Any]:
    repaired = _repair_trailing_commas(text)
    attempts = (text,) if repaired == text else (text, repaired)
    for attempt in attempts:
        try:
            return True, json.loads(attempt, strict=False)
        except (ValueError, RecursionError):
            continue
    return False, None


def _strip_outer_fence(text: str) -> str:
    if text.startswith("```"):
        start = 3
        while start < len(text):
            char = text[start]
            if not (char.isascii() and (char.isalnum() or char in "_-")):
                break
            start += 1
        text = text[start:].lstrip()
    if text.endswith("```"):
        text = text[:-3].rstrip()
    return text.strip()


def _iter_fenced_blocks(text: str) -> Iterator[str]:
    # Pair delimiters using literal searches. Whitespace followed by an
    # unclosed fence must not trigger regex backtracking over the same suffix.
    position = 0
    while True:
        opening = text.find("```", position)
        if opening < 0:
            return
        closing = text.find("```", opening + 3)
        if closing < 0:
            return
        block = text[opening + 3:closing]
        if block[:4].lower() == "json":
            block = block[4:]
        yield block.strip()
        position = closing + 3


def extract_json(text: str) -> Any:
    """Best-effort JSON extraction from model output."""
    if not text:
        raise ValueError("模型返回为空")
    _check_text_size(text)
    stripped = text.strip()
    if not stripped:
        raise ValueError("模型返回为空")
    candidate = _strip_outer_fence(stripped)
    ok, parsed = _try_loads(candidate)
    if ok:
        return parsed
    for index, block in enumerate(_iter_fenced_blocks(stripped)):
        if index >= MAX_JSON_CANDIDATES:
            raise ValueError("模型 JSON 候选数量超过安全上限")
        if not block:
            continue
        ok, parsed = _try_loads(block)
        if ok:
            return parsed
    for sliced in _iter_json_candidates(candidate):
        ok, parsed = _try_loads(sliced)
        if ok:
            return parsed
    raise ValueError("模型输出中找不到合法的 JSON")


def _iter_json_candidates(text: str) -> Iterator[str]:
    """Scan once, preserving arrays and recovering inside unclosed wrappers.

    A completed parent replaces its children. Only spans are stored, with a
    bounded overflow sentinel; a valid array can contain any number of items
    without retaining a candidate string for each nested object.
    """
    _check_text_size(text)
    stack: list[tuple[str, int, int]] = []
    completed: list[tuple[int, int]] = []
    in_string = False
    escaped = False
    yielded = 0
    for index in range(len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"' and stack:
            in_string = True
        elif char in "[{":
            if len(stack) >= MAX_JSON_DEPTH:
                raise ValueError("模型 JSON 嵌套深度超过安全上限")
            stack.append((char, index, len(completed)))
        elif char in "]}" and stack:
            opener, start, mark = stack.pop()
            if (opener, char) not in (("{", "}"), ("[", "]")):
                stack.clear()
            else:
                del completed[mark:]
                if len(completed) <= MAX_JSON_CANDIDATES:
                    completed.append((start, index + 1))
            if not stack:
                for start, end in completed:
                    if yielded >= MAX_JSON_CANDIDATES:
                        raise ValueError("模型 JSON 候选数量超过安全上限")
                    yielded += 1
                    yield text[start:end]
                completed.clear()
    for start, end in completed:
        if yielded >= MAX_JSON_CANDIDATES:
            raise ValueError("模型 JSON 候选数量超过安全上限")
        yielded += 1
        yield text[start:end]


def _iter_balanced_slices(text: str, opener: str = "{", closer: str = "}") -> list[str]:
    return [part for part in _iter_json_candidates(text)
            if part.startswith(opener) and part.endswith(closer)]


def _balanced_slice(text: str, opener: str = "{", closer: str = "}") -> str | None:
    slices = _iter_balanced_slices(text, opener, closer)
    return slices[0] if slices else None


def build_provider(runtime: RuntimeLLMSettings) -> LLMProvider:
    from ...config import get_settings

    if runtime.provider == "deepseek":
        settings = get_settings()
        return DeepSeekProvider(
            api_key=runtime.api_key,
            base_url=runtime.base_url,
            model=runtime.model,
            timeout=settings.llm_timeout_sec,
            max_retries=settings.llm_max_retries,
        )
    return MockProvider()


class LLMService:
    """One instance per operation; cheap to construct."""

    def __init__(self, runtime: RuntimeLLMSettings | None = None) -> None:
        self.runtime = runtime or load_runtime_llm()
        self.provider = build_provider(self.runtime)

    @property
    def offline(self) -> bool:
        return self.runtime.offline

    def generate(
        self,
        *,
        prompt_key: str,
        schema: type[TModel],
        purpose: str | None = None,
        temperature: float | None = None,
        max_tokens: int = 2400,
        mock_context: dict | None = None,
        retries: int = 1,
        **render_values: Any,
    ) -> TModel:
        prompt = load_prompt(prompt_key)
        system_prompt, user_prompt = prompt.render_parts(**render_values)
        attempts = 1 + max(0, retries)
        last_error = ""
        deadline = new_deadline()

        for attempt in range(attempts):
            request = LLMRequest(
                purpose=purpose or prompt.key,
                system=system_prompt,
                user=user_prompt,
                temperature=self.runtime.temperature if temperature is None else temperature,
                max_tokens=max_tokens,
                json_mode=True,
                mock_context=mock_context or {},
                deadline=deadline,
            )
            prompt_chars = len(system_prompt) + len(user_prompt)
            try:
                result = self.provider.complete(request)
            except LLMError as exc:
                self._log(purpose or prompt.key, request, prompt_chars, 0, 0, False, str(exc))
                raise
            except Exception as exc:  # pragma: no cover - defensive
                self._log(purpose or prompt.key, request, prompt_chars, 0, 0, False, str(exc))
                raise LLMError(f"模型调用异常：{exc}") from exc

            try:
                payload = extract_json(result.text)
                parsed = schema.model_validate(payload)
            except (ValueError, ValidationError) as exc:
                last_error = str(exc)
                self._log(
                    purpose or prompt.key,
                    request,
                    prompt_chars,
                    len(result.text),
                    result.latency_ms,
                    False,
                    last_error[:500],
                )
                if attempt + 1 < attempts:
                    user_prompt = (
                        user_prompt
                        + "\n\n上一次输出无法通过 JSON 校验，错误为：\n"
                        + last_error[:600]
                        + "\n请只输出符合要求的 JSON，不要包含任何解释文字或代码块标记。"
                    )
                    continue
                raise LLMOutputError(f"模型输出不符合约定格式：{last_error[:300]}") from exc

            self._log(
                purpose or prompt.key,
                request,
                prompt_chars,
                len(result.text),
                result.latency_ms,
                True,
                "",
            )
            return parsed

        raise LLMOutputError(f"模型输出不符合约定格式：{last_error[:300]}")

    def _log(
        self,
        purpose: str,
        request: LLMRequest,
        prompt_chars: int,
        completion_chars: int,
        latency_ms: int,
        ok: bool,
        error: str,
    ) -> None:
        try:
            with db_session() as session:
                session.add(
                    AiCall(
                        provider=self.provider.name,
                        model=self.provider.model,
                        purpose=purpose,
                        prompt_chars=prompt_chars,
                        completion_chars=completion_chars,
                        latency_ms=latency_ms,
                        ok=ok,
                        error=error,
                    )
                )
        except Exception:  # pragma: no cover - telemetry must never break a request
            return


def llm_service() -> LLMService:
    return LLMService()
