"""OpenAI-compatible chat completions provider."""

from __future__ import annotations

import re
import time
import zlib
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from .base import LLMError, LLMRequest, LLMResult
from .budget import model_budget, new_deadline, remaining
from .network_policy import check_model_endpoint

RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}
# A non-streaming JSON completion should remain small even when the upstream
# ignores max_tokens. The wire budget also bounds empty compressed frames.
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
PREFERRED_CHAT_MODELS = (
    "deepseek-chat", "gpt-4o-mini", "gpt-4.1-mini", "qwen-plus", "qwen-turbo",
    "glm-4-flash", "gpt-4o", "gpt-4.1",
)
NON_CHAT_MARKERS = (
    "embedding", "rerank", "whisper", "tts", "dall-e", "stable-diffusion",
    "text-to-speech", "speech-to-text", "text-to-image", "image-generation",
    "gpt-image", "midjourney", "flux", "moderation", "sora", "veo",
    "-realtime", "-audio", "-transcribe",
)


_URL_RE = re.compile(r"https?://[^\s'\"<>]+", re.IGNORECASE)
_BEARER_RE = re.compile(r"(Bearer\s+)[^\s'\"<>]+", re.IGNORECASE)


def _read_bounded_response(client: httpx.Client, method: str, url: str, *, deadline: float, **kwargs) -> httpx.Response:
    """Read HTTP responses with bounded wire and decompressed allocations.

    HTTPX iter_bytes chunks *after* decoding a whole wire chunk, so a tiny gzip
    body can allocate arbitrarily much memory before its consumer sees bytes.
    Decode the negotiated encodings ourselves, with zlib's max_length budget.
    """
    headers = {**kwargs.pop("headers", {}), "Accept-Encoding": "gzip, deflate"}
    limit_error = "模型接口响应超过 4MiB 安全上限，请减少输出或检查渠道"
    with client.stream(method, url, headers=headers, **kwargs) as response:
        remaining(deadline)
        # MockTransport and custom transports may supply an already-read body.
        if response.is_stream_consumed:
            content = response.content
            if len(content) > MAX_RESPONSE_BYTES:
                raise LLMError(limit_error)
        else:
            encoding = response.headers.get("content-encoding", "identity").strip().lower()
            if encoding not in {"identity", "gzip", "deflate"}:
                raise LLMError("模型接口返回不支持的压缩编码，请使用 gzip、deflate 或未压缩响应")
            wire_limit = MAX_RESPONSE_BYTES if encoding == "identity" else MAX_RESPONSE_BYTES * 2
            try:
                declared = int(response.headers.get("content-length", "0"))
            except ValueError:
                declared = 0
            if declared > wire_limit:
                raise LLMError(limit_error)
            decoded = bytearray()
            wire_size = 0
            prefix = bytearray()
            decoder = zlib.decompressobj(16 + zlib.MAX_WBITS) if encoding == "gzip" else None
            for chunk in response.iter_raw():
                remaining(deadline)
                wire_size += len(chunk)
                if wire_size > wire_limit:
                    raise LLMError(limit_error)
                if encoding == "identity":
                    if len(decoded) + len(chunk) > MAX_RESPONSE_BYTES:
                        raise LLMError(limit_error)
                    decoded.extend(chunk)
                    continue
                if encoding == "deflate" and decoder is None:
                    # Some compatible gateways send raw RFC1951 deflate. Wait
                    # for two bytes so a split zlib header is also recognized.
                    prefix.extend(chunk)
                    if len(prefix) < 2:
                        continue
                    wrapped = prefix[0] & 15 == 8 and (prefix[0] * 256 + prefix[1]) % 31 == 0
                    decoder = zlib.decompressobj(zlib.MAX_WBITS if wrapped else -zlib.MAX_WBITS)
                    chunk = bytes(prefix)
                    prefix.clear()
                pending = chunk
                while pending:
                    if decoder.eof:
                        if encoding != "gzip":
                            raise httpx.DecodingError("Unexpected compressed response data")
                        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
                    try:
                        part = decoder.decompress(pending, MAX_RESPONSE_BYTES - len(decoded) + 1)
                    except zlib.error as exc:
                        raise httpx.DecodingError("Invalid compressed model response") from exc
                    if len(decoded) + len(part) > MAX_RESPONSE_BYTES:
                        raise LLMError(limit_error)
                    decoded.extend(part)
                    pending = decoder.unused_data if decoder.eof else decoder.unconsumed_tail
            if encoding != "identity" and (decoder is None or not decoder.eof):
                raise httpx.DecodingError("Incomplete compressed model response")
            content = bytes(decoded)
        decoded_headers = dict(response.headers)
        decoded_headers.pop("content-encoding", None)
        decoded_headers.pop("content-length", None)
        return httpx.Response(response.status_code, headers=decoded_headers, content=content, request=response.request)


def _strip_url_secrets(match: re.Match[str]) -> str:
    raw = match.group(0)
    try:
        parsed = urlsplit(raw)
        host = parsed.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        netloc = f"{host}:{parsed.port}" if parsed.port else host
        if not netloc:
            netloc = parsed.netloc.rsplit("@", 1)[-1]
        query = "[REDACTED]" if parsed.query else ""
        return urlunsplit((parsed.scheme, netloc, parsed.path, query, ""))
    except Exception:
        # Provider diagnostics can contain malformed upstream URLs. A parser
        # failure must never turn off credential/query redaction.
        return "[REDACTED URL]"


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
        self.base_url = base_url.strip()
        self.model = model
        self.timeout = timeout
        self.max_retries = max(1, max_retries)

    @property
    def _endpoint(self) -> str:
        return self._api_url("chat/completions")

    @property
    def _models_endpoint(self) -> str:
        return self._api_url("models")

    def _api_url(self, resource: str) -> str:
        parsed = urlsplit(self.base_url)
        path = parsed.path.rstrip("/")
        if path.endswith("/chat/completions"):
            path = path[: -len("/chat/completions")]
        return urlunsplit((parsed.scheme, parsed.netloc, f"{path}/{resource}", parsed.query, ""))

    def discover_model(self) -> str:
        """Prefer known chat models, retaining relay aliases as a fallback."""
        if not self.api_key:
            raise LLMError("API Key 未配置")
        check_model_endpoint(self.base_url)
        try:
            deadline = new_deadline()
            with model_budget.attempt(deadline) as left, httpx.Client(timeout=min(self.timeout, 20.0, left)) as client:
                response = _read_bounded_response(client, "GET",
                    self._models_endpoint, deadline=deadline,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                )
        except httpx.TimeoutException as exc:
            raise LLMError("获取模型列表超时") from exc
        except httpx.HTTPError as exc:
            raise LLMError(f"获取模型列表失败：{self._redact_sensitive(str(exc))}") from exc

        if response.status_code != 200:
            detail = self._extract_error(response)
            if response.status_code in {401, 403}:
                raise LLMError(f"API Key 无效或无权限：{detail}")
            raise LLMError(f"获取模型列表失败（HTTP {response.status_code}）：{detail}")
        try:
            data = response.json()
        except ValueError as exc:
            raise LLMError("模型列表格式异常：响应不是有效的 JSON") from exc
        models = data.get("data") if isinstance(data, dict) else None
        candidates: list[str] = []
        if isinstance(models, list):
            for item in models:
                model_id = item.get("id") if isinstance(item, dict) else None
                if isinstance(model_id, str) and model_id.strip():
                    model_id = model_id.strip()
                    if not any(marker in model_id.lower() for marker in NON_CHAT_MARKERS):
                        candidates.append(model_id)
        for preferred in PREFERRED_CHAT_MODELS:
            for candidate in candidates:
                if candidate.lower().rsplit("/", 1)[-1] == preferred:
                    return candidate
        if candidates:
            return candidates[0]
        raise LLMError("接口没有返回可用的聊天模型；请在高级设置中填写中转站或服务商提供的模型名称")

    def complete(self, request: LLMRequest) -> LLMResult:
        if not self.api_key:
            raise LLMError("API Key 未配置")
        check_model_endpoint(self.base_url)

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

        deadline = request.deadline if request.deadline is not None else new_deadline()

        def post():
            with model_budget.attempt(deadline, request.max_tokens) as left:
                sent = time.perf_counter()
                data = {}
                failed = True
                try:
                    with httpx.Client(timeout=min(self.timeout, left)) as client:
                        response = _read_bounded_response(client, "POST", self._endpoint, deadline=deadline,
                                                          timeout=min(self.timeout, remaining(deadline)),
                                                          json=payload, headers=headers)
                    if response.status_code == 200:
                        try:
                            body = response.json()
                        except ValueError as exc:
                            raise LLMError("模型返回格式异常：响应不是有效的 JSON") from exc
                        if not isinstance(body, dict):
                            raise LLMError("模型返回格式异常：响应须为 JSON 对象")
                        data = body
                        failed = False
                    return response, data
                finally:
                    model_budget.record_response(request.purpose, self.model, time.perf_counter() - sent,
                                                 failed, data.get("usage"))

        last_error = "未知错误"
        for attempt in range(self.max_retries):
            if attempt:
                if remaining(deadline) <= self._backoff(attempt - 1):
                    raise LLMError("模型重试时间预算不足，已停止重试")
                self._sleep(attempt - 1)
            started = time.perf_counter()
            try:
                response, data = post()
                if "response_format" in payload and self._unsupported_json_format(response):
                    payload.pop("response_format")
                    response, data = post()
            except httpx.TimeoutException:
                last_error = "请求超时"
                continue
            except httpx.HTTPError as exc:  # network level
                last_error = f"网络错误：{self._redact_sensitive(str(exc))}"
                continue

            if response.status_code == 200:
                choices = data.get("choices")
                if not isinstance(choices, list) or not choices:
                    raise LLMError("模型返回格式异常：缺少有效的 choices 列表")
                choice = choices[0]
                message = choice.get("message") if isinstance(choice, dict) else None
                if not isinstance(message, dict):
                    raise LLMError("模型返回格式异常：缺少有效的 message 对象")
                content = message.get("content")
                if not isinstance(content, str):
                    raise LLMError("模型返回格式异常：content 须为文本")
                if not content.strip():
                    raise LLMError("模型返回内容为空，请稍后重试")
                return LLMResult(
                    text=content,
                    provider=self.name,
                    model=data.get("model") or self.model,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    prompt_chars=len(request.system) + len(request.user),
                    completion_chars=len(content),
                )

            detail = self._extract_error(response)
            if response.status_code in {401, 403}:
                raise LLMError(f"API Key 无效或无权限：{detail}")
            if response.status_code == 402:
                raise LLMError("渠道账户余额不足，请检查服务商或中转站的账户余额。")
            if response.status_code in RETRYABLE_STATUS:
                last_error = f"HTTP {response.status_code}：{detail}"
                continue
            raise LLMError(f"模型调用失败（HTTP {response.status_code}）：{detail}")

        raise LLMError(f"模型调用重试 {self.max_retries} 次后仍失败：{last_error}")

    @staticmethod
    def _unsupported_json_format(response: httpx.Response) -> bool:
        if response.status_code not in {400, 422}:
            return False
        try:
            body = response.json()
        except ValueError:
            return False
        error = body.get("error", body) if isinstance(body, dict) else None
        if not isinstance(error, dict):
            return False
        param = str(error.get("param") or "").lower()
        if param and param != "response_format" and not param.startswith("response_format."):
            return False
        code = str(error.get("code") or "").lower()
        if any(marker in code for marker in (
            "model", "auth", "key", "quota", "balance", "billing", "rate_limit",
            "context", "content_filter", "invalid_value",
        )):
            return False
        message = str(error.get("message") or "").lower()
        rejection = r"(?:unsupported|not supported|does not support|unknown|unrecognized|unexpected|not allowed|不支持|未知参数)"
        if param:
            return bool(re.search(rejection, message + " " + code))
        field = r"(?:response_format|response format|json_object|json mode|json_mode)"
        quoted_field = rf"[\s'\"`]*{field}\b[\s'\"`]*"
        parameter = r"(?:(?:request )?(?:parameter|argument|field|format)\s*[:=]?\s*)?"
        return any(re.search(pattern, message) for pattern in (
            rf"(?:unsupported|unknown|unrecognized|unexpected)\s+{parameter}{quoted_field}",
            rf"{quoted_field}(?:(?:parameter|argument|field|format)\s+)?(?:(?:is|are)\s+)?{rejection}",
            rf"(?:does not support|doesn't support|不支持)\s*(?:the\s+)?{parameter}{quoted_field}",
        ))

    def _redact_sensitive(self, text: str) -> str:
        redacted = text or ""
        if self.api_key and len(self.api_key) >= 4:
            redacted = redacted.replace(self.api_key, "[REDACTED]")
        redacted = _BEARER_RE.sub(r"\1[REDACTED]", redacted)
        redacted = _URL_RE.sub(_strip_url_secrets, redacted)
        return redacted

    def _extract_error(self, response: httpx.Response) -> str:
        try:
            body = response.json()
            error = body.get("error") or {}
            raw = str(error.get("message") or body)
        except Exception:
            raw = response.text or ""
        return self._redact_sensitive(raw)[:300]

    @staticmethod
    def _backoff(attempt: int) -> float:
        return min(8.0, 1.2 * (2 ** min(attempt, 3)))

    @staticmethod
    def _sleep(attempt: int) -> None:
        time.sleep(DeepSeekProvider._backoff(attempt))
