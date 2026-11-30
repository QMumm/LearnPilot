"""Runtime LLM settings: database overrides on top of environment defaults."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select

from ..config import get_settings
from ..db import db_session
from ..models import AppSetting

LLM_SETTINGS_KEY = "llm"


@dataclass(frozen=True, slots=True)
class RuntimeLLMSettings:
    requested_provider: str
    provider: str
    model: str
    base_url: str
    api_key: str
    temperature: float
    source: str

    @property
    def offline(self) -> bool:
        return self.provider == "mock"

    @property
    def provider_label(self) -> str:
        return "离线模拟" if self.offline else "DeepSeek"

    def masked_key(self) -> str:
        if not self.api_key:
            return ""
        if len(self.api_key) <= 8:
            return "*" * len(self.api_key)
        return f"{self.api_key[:4]}{'*' * 6}{self.api_key[-4:]}"

    def notice(self) -> str:
        if self.offline:
            if self.requested_provider in {"deepseek", "auto"} and not self.api_key:
                return "未检测到 API Key，当前使用离线模拟引擎生成题目与评分，结果用于流程演示。"
            return "已手动切换到离线模拟引擎。"
        return ""


def _read_overrides() -> dict:
    with db_session() as session:
        row = session.get(AppSetting, LLM_SETTINGS_KEY)
        return dict(row.value_json or {}) if row else {}


def load_runtime_llm() -> RuntimeLLMSettings:
    base = get_settings()
    overrides = {}
    try:
        overrides = _read_overrides()
    except Exception:  # pragma: no cover - settings must never break requests
        overrides = {}

    requested = str(overrides.get("provider") or base.llm_provider or "auto").lower()
    api_key = str(overrides.get("api_key") or base.deepseek_api_key or "").strip()
    model = str(overrides.get("model") or base.deepseek_model or "deepseek-chat").strip()
    base_url = str(overrides.get("base_url") or base.deepseek_base_url or "https://api.deepseek.com").strip()
    temperature = float(overrides.get("temperature", 0.3) or 0.3)

    if requested == "mock":
        provider = "mock"
    elif requested == "deepseek":
        provider = "deepseek" if api_key else "mock"
    else:  # auto
        provider = "deepseek" if api_key else "mock"

    source = "database" if overrides else "environment"
    return RuntimeLLMSettings(
        requested_provider=requested,
        provider=provider,
        model=model,
        base_url=base_url,
        api_key=api_key,
        temperature=temperature,
        source=source,
    )


def save_llm_settings(payload: dict) -> RuntimeLLMSettings:
    current = _read_overrides()
    for key in ("provider", "model", "base_url", "temperature"):
        if key in payload and payload[key] is not None:
            current[key] = payload[key]
    if payload.get("api_key") is not None:
        api_key = str(payload["api_key"]).strip()
        # 空字符串表示清除，特殊占位符表示"保持原值"
        current["api_key"] = "" if api_key in {"__clear__", "-"} else api_key
    with db_session() as session:
        row = session.get(AppSetting, LLM_SETTINGS_KEY)
        if row is None:
            row = AppSetting(key=LLM_SETTINGS_KEY, value_json=current)
            session.add(row)
        else:
            row.value_json = current
            session.add(row)
        session.flush()
        row_id = row.key
        assert row_id == LLM_SETTINGS_KEY
    return load_runtime_llm()
