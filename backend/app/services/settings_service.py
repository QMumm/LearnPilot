"""Runtime LLM settings: database overrides on top of environment defaults."""

from __future__ import annotations

from dataclasses import dataclass
import logging

from sqlalchemy import update

from ..config import get_settings
from ..db import db_session
from ..models import AppSetting
from ..schemas import SettingsIn
from ..tenancy import current_namespace

LLM_SETTINGS_KEY = "llm"
logger = logging.getLogger("learnpilot.settings")


class ModelSettingsUnavailable(RuntimeError):
    """Saved routing/credential choices cannot be safely determined."""

    def __init__(self) -> None:
        super().__init__("模型设置暂时不可用，请稍后重试；不会回退到其他模型配置。")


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
        return "离线模拟" if self.offline else "OpenAI 兼容渠道"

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


def _stored_values(row: AppSetting | None) -> dict:
    if row is None:
        return {}
    if not isinstance(row.value_json, dict):
        raise ValueError("Stored model settings must be a JSON object")
    SettingsIn.model_validate(row.value_json)
    return dict(row.value_json)


def _read_overrides() -> dict:
    with db_session() as session:
        return _stored_values(session.get(AppSetting, LLM_SETTINGS_KEY))


def _unavailable(exc: Exception) -> ModelSettingsUnavailable:
    # Database errors can include SQL parameters, API keys and private paths.
    logger.warning("Model settings unavailable (%s)", type(exc).__name__)
    return ModelSettingsUnavailable()


def _merge_overrides(current: dict, payload: dict) -> dict:
    """Apply the same partial-update semantics to persistence and previews."""
    merged = dict(current)
    for key in ("provider", "model", "base_url", "temperature"):
        if key in payload and payload[key] is not None:
            value = payload[key]
            merged[key] = value.strip() if key in {"model", "base_url"} else value
    if payload.get("api_key") is not None:
        api_key = str(payload["api_key"]).strip()
        # Missing means preserve/inherit; an explicit empty value means clear.
        merged["api_key"] = "" if api_key in {"__clear__", "-"} else api_key
    return merged


def load_runtime_llm(temporary_overrides: dict | None = None) -> RuntimeLLMSettings:
    """Resolve saved settings, optionally previewing a non-persistent update."""
    try:
        overrides = _read_overrides()
        source = "preview" if temporary_overrides else ("database" if overrides else "environment")
        if temporary_overrides is not None:
            overrides = _merge_overrides(overrides, temporary_overrides)
        return _runtime_from_overrides(overrides, source=source)
    except Exception as exc:
        # Absence is a valid first-use default; failure is not. In particular,
        # never resurrect an explicitly cleared key or an old environment URL.
        raise _unavailable(exc) from exc


def _runtime_from_overrides(overrides: dict, *, source: str) -> RuntimeLLMSettings:
    base = get_settings()

    requested = str(overrides.get("provider") or base.llm_provider or "auto").strip().lower()
    # Server environment credentials belong to the original administrator.
    inherited_key = base.deepseek_api_key if current_namespace() == "local" else ""
    api_key = str(overrides.get("api_key", inherited_key) or "").strip()
    model = str(overrides["model"] if "model" in overrides else base.deepseek_model or "deepseek-chat").strip()
    base_url = str(overrides.get("base_url") or base.deepseek_base_url or "https://api.deepseek.com").strip()
    temperature = overrides.get("temperature")
    temperature = float(0.3 if temperature is None else temperature)

    if requested == "mock":
        provider = "mock"
    elif requested == "deepseek":
        provider = "deepseek" if api_key else "mock"
    else:  # auto
        provider = "deepseek" if api_key else "mock"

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
    try:
        with db_session() as session:
            # Acquire SQLite's write lock before reading, including first save
            # when the settings row is absent. Partial updates must merge with
            # the latest committed values, particularly an explicit key clear.
            session.execute(update(AppSetting).where(AppSetting.key == LLM_SETTINGS_KEY)
                            .values(key=AppSetting.key))
            row = session.get(AppSetting, LLM_SETTINGS_KEY)
            current = _merge_overrides(_stored_values(row), payload)
            runtime = _runtime_from_overrides(current, source="database")
            if row is None:
                row = AppSetting(key=LLM_SETTINGS_KEY, value_json=current)
                session.add(row)
            else:
                row.value_json = current
            session.flush()
    except Exception as exc:
        raise _unavailable(exc) from exc
    # Return this save's committed snapshot. A second read can fail after a
    # successful commit or return a different tab's later configuration.
    return runtime
