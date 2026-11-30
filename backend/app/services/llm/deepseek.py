"""DeepSeek (OpenAI-compatible) provider."""

from __future__ import annotations

import time
from typing import Any

import httpx

from .base import LLMError, LLMRequest, LLMResult

RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


class DeepSeekProvider:
    name = "deepseek"

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://api.deepseek.com",
        model: str = "deepseek-chat",
        timeout: float = 120.0,
        max_retries: int = 3,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.max_retries = max(1, max_retries)

    @property
    def _endpoint(self) -> str:
        base = self.base_url
        if base.endswith("/chat/completions"):
            return base
        if base.endswith("/v1"):
            return f"{base}/chat/completions"
        return f"{base}/chat/completions"

    def complete(self, request: LLMRequest) -> LLMResult:
        if not self.api_key:
            raise LLMError("DeepSeek API Key 未配置")

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.user},
            ],
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
            "stream": False,
        }
        if request.json_mode:
            payload["response_format"] = {"type": "json_object"}

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        last_error = "未知错误"
        for attempt in range(self.max_retries):
            started = time.perf_counter()
            try:
                with httpx.Client(timeout=self.timeout) as client:
                    response = client.post(self._endpoint, json=payload, headers=headers)
            except httpx.TimeoutException:
                last_error = "请求超时"
                self._sleep(attempt)
                continue
            except httpx.HTTPError as exc:  # network level
                last_error = f"网络错误：{exc}"
                self._sleep(attempt)
                continue

            if response.status_code == 200:
                data = response.json()
                try:
                    content = data["choices"][0]["message"]["content"]
                except (KeyError, IndexError, TypeError) as exc:
                    raise LLMError(f"模型返回格式异常：{exc}") from exc
                usage = data.get("usage") or {}
                return LLMResult(
                    text=content or "",
                    provider=self.name,
                    model=data.get("model") or self.model,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    prompt_chars=len(request.system) + len(request.user),
                    completion_chars=len(content or ""),
                )

            detail = self._extract_error(response)
            if response.status_code in {401, 403}:
                raise LLMError(f"API Key 无效或无权限：{detail}")
            if response.status_code == 402:
                raise LLMError("账户余额不足，请充值或在设置中切换到离线模拟。")
            if response.status_code in RETRYABLE_STATUS:
                last_error = f"HTTP {response.status_code}：{detail}"
                self._sleep(attempt)
                continue
            raise LLMError(f"模型调用失败（HTTP {response.status_code}）：{detail}")

        raise LLMError(f"模型调用重试 {self.max_retries} 次后仍失败：{last_error}")

    @staticmethod
    def _extract_error(response: httpx.Response) -> str:
        try:
            body = response.json()
            error = body.get("error") or {}
            return str(error.get("message") or body)[:300]
        except Exception:
            return (response.text or "")[:300]

    @staticmethod
    def _sleep(attempt: int) -> None:
        time.sleep(min(8.0, 1.2 * (2**attempt)))
