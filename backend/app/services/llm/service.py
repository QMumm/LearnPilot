"""LLM orchestration: prompt rendering, provider call, JSON repair, validation."""

from __future__ import annotations

import json
import re
import time
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from ...db import db_session
from ...models import AiCall
from ...prompting import load_prompt
from ..settings_service import RuntimeLLMSettings, load_runtime_llm
from .base import LLMError, LLMProvider, LLMRequest
from .deepseek import DeepSeekProvider
from .mock import MockProvider

TModel = TypeVar("TModel", bound=BaseModel)

_FENCE_RE = re.compile(r"^```[a-zA-Z0-9_-]*\s*|\s*```$")
_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")


def extract_json(text: str) -> Any:
    """Best-effort JSON extraction from model output."""
    if not text or not text.strip():
        raise ValueError("模型返回为空")
    candidate = _FENCE_RE.sub("", text.strip()).strip()
    for attempt in (candidate, _TRAILING_COMMA_RE.sub(r"\1", candidate)):
        try:
            return json.loads(attempt, strict=False)
        except json.JSONDecodeError:
            pass
    sliced = _balanced_slice(candidate) or _balanced_slice(candidate, "[", "]")
    if sliced:
        for attempt in (sliced, _TRAILING_COMMA_RE.sub(r"\1", sliced)):
            try:
                return json.loads(attempt, strict=False)
            except json.JSONDecodeError:
                continue
    raise ValueError("模型输出中找不到合法的 JSON")


def _balanced_slice(text: str, opener: str = "{", closer: str = "}") -> str | None:
    start = text.find(opener)
    if start < 0:
        return None
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == opener:
            depth += 1
        elif char == closer:
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return text[start:]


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
        user_prompt = prompt.render(**render_values)
        attempts = 1 + max(0, retries)
        last_error = ""

        for attempt in range(attempts):
            request = LLMRequest(
                purpose=purpose or prompt.key,
                system=prompt.system,
                user=user_prompt,
                temperature=self.runtime.temperature if temperature is None else temperature,
                max_tokens=max_tokens,
                json_mode=True,
                mock_context=mock_context or {},
            )
            started = time.perf_counter()
            try:
                result = self.provider.complete(request)
            except LLMError as exc:
                self._log(purpose or prompt.key, request, len(user_prompt), 0, 0, False, str(exc))
                raise
            except Exception as exc:  # pragma: no cover - defensive
                self._log(purpose or prompt.key, request, len(user_prompt), 0, 0, False, str(exc))
                raise LLMError(f"模型调用异常：{exc}") from exc

            try:
                payload = extract_json(result.text)
                parsed = schema.model_validate(payload)
            except (ValueError, ValidationError) as exc:
                last_error = str(exc)
                self._log(
                    purpose or prompt.key,
                    request,
                    len(user_prompt),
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
                raise LLMError(f"模型输出不符合约定格式：{last_error[:300]}") from exc

            self._log(
                purpose or prompt.key,
                request,
                len(user_prompt),
                len(result.text),
                result.latency_ms,
                True,
                "",
            )
            return parsed

        raise LLMError(f"模型输出不符合约定格式：{last_error[:300]}")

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
