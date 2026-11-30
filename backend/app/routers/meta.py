"""Health, settings and dashboard stats."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ..schemas import SettingsIn, SettingsOut, StatsOverview
from ..services import analytics
from ..services.llm import LLMError, LLMRequest, build_provider
from ..services.settings_service import load_runtime_llm, save_llm_settings

router = APIRouter()


@router.get("/health")
def health() -> dict:
    runtime = load_runtime_llm()
    return {
        "status": "ok",
        "provider": runtime.provider,
        "model": runtime.model,
        "offline": runtime.offline,
    }


def _settings_payload(runtime) -> dict:  # noqa: ANN001
    return {
        "provider": runtime.requested_provider,
        "provider_label": runtime.provider_label,
        "model": runtime.model,
        "base_url": runtime.base_url,
        "api_key_set": bool(runtime.api_key),
        "api_key_masked": runtime.masked_key(),
        "temperature": runtime.temperature,
        "offline": runtime.offline,
        "notice": runtime.notice(),
        "options": {
            "providers": [
                {"value": "auto", "label": "自动（有 Key 用 DeepSeek，否则离线）"},
                {"value": "deepseek", "label": "DeepSeek API"},
                {"value": "mock", "label": "离线模拟引擎"},
            ],
            "models": ["deepseek-chat", "deepseek-reasoner"],
        },
    }


@router.get("/settings", response_model=SettingsOut)
def read_settings() -> dict:
    return _settings_payload(load_runtime_llm())


@router.put("/settings", response_model=SettingsOut)
def update_settings(payload: SettingsIn) -> dict:
    data = payload.model_dump(exclude_none=True)
    runtime = save_llm_settings(data)
    return _settings_payload(runtime)


@router.post("/settings/test")
def test_settings() -> dict:
    runtime = load_runtime_llm()
    provider = build_provider(runtime)
    if provider.name == "mock":
        return {"ok": True, "provider": "mock", "message": "离线模拟引擎可用，无需联网。"}
    try:
        result = provider.complete(
            LLMRequest(
                purpose="connectivity_test",
                system="你是一个连通性测试助手，只需回复 JSON。",
                user='请回复 {"ok": true}',
                temperature=0.0,
                max_tokens=32,
                json_mode=True,
            )
        )
    except LLMError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "ok": True,
        "provider": provider.name,
        "model": result.model,
        "latency_ms": result.latency_ms,
        "message": "连接成功，模型可用。",
    }


@router.get("/stats/overview", response_model=StatsOverview)
def stats_overview() -> dict:
    return analytics.overview()
