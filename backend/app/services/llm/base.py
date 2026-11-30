"""Provider protocol and request/result envelopes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


class LLMError(RuntimeError):
    """Raised when a provider cannot return usable output."""


@dataclass(slots=True)
class LLMRequest:
    purpose: str
    system: str
    user: str
    temperature: float = 0.4
    max_tokens: int = 2200
    json_mode: bool = True
    mock_context: dict = field(default_factory=dict)


@dataclass(slots=True)
class LLMResult:
    text: str
    provider: str
    model: str
    latency_ms: int = 0
    prompt_chars: int = 0
    completion_chars: int = 0


@runtime_checkable
class LLMProvider(Protocol):
    name: str
    model: str

    def complete(self, request: LLMRequest) -> LLMResult: ...
