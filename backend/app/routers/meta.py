"""Health, settings and dashboard stats."""

from __future__ import annotations

from dataclasses import replace

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from sqlalchemy import text

from ..capacity import limit_history_reads
from ..db import db_session

from ..schemas import ReviewSchedule, SettingsIn, SettingsOut, StatsOverview, WeeklyReport
from ..services.weekly import weekly_report
from ..services import analytics
from ..services.llm import LLMError, LLMRequest, build_provider
from ..services.settings_service import load_runtime_llm, save_llm_settings
from ..services.review_settings import load_review_schedule, save_review_schedule

router = APIRouter()


@router.get("/health/live")
async def liveness() -> dict:
    return {"status": "ok"}


@router.get("/health/ready")
def readiness():
    from ..config import get_settings
    from ..services.jobs import runner

    try:
        with db_session() as session:
            session.execute(text("SELECT 1"))
        if get_settings().auth_enabled:
            from ..auth import control_db

            with control_db() as connection:
                connection.execute("SELECT count(*) FROM users").fetchone()
        if get_settings().worker_threads > 0 and not runner.healthy:
            raise RuntimeError("Background workers unavailable")
    except Exception:
        return JSONResponse(status_code=503, content={"status": "unavailable"})
    return {"status": "ok"}


@router.get('/settings/review', response_model=ReviewSchedule)
def read_review_settings() -> ReviewSchedule:
    return load_review_schedule()


@router.put('/settings/review', response_model=ReviewSchedule)
def update_review_settings(payload: ReviewSchedule) -> ReviewSchedule:
    return save_review_schedule(payload)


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
                {"value": "auto", "label": "自动（有 Key 使用兼容渠道，否则离线）"},
                {"value": "deepseek", "label": "OpenAI 兼容渠道"},
                {"value": "mock", "label": "离线模拟引擎"},
            ],
            "models": [],
        },
    }


@router.get("/settings", response_model=SettingsOut)
def read_settings() -> dict:
    return _settings_payload(load_runtime_llm())


@router.put("/settings", response_model=SettingsOut)
def update_settings(payload: SettingsIn) -> dict:
    data = payload.model_dump(exclude_none=True)
    preview = load_runtime_llm(data)
    if not preview.offline and not preview.model:
        try:
            data["model"] = build_provider(preview).discover_model()
        except LLMError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    runtime = save_llm_settings(data)
    return _settings_payload(runtime)


@router.post("/settings/test")
def test_settings(payload: SettingsIn | None = None) -> dict:
    runtime = load_runtime_llm(payload.model_dump(exclude_none=True) if payload is not None else None)
    provider = build_provider(runtime)
    if provider.name == "mock":
        return {"ok": True, "provider": "mock", "model": runtime.model, "message": "离线模拟引擎可用，无需联网。"}
    try:
        if not runtime.model:
            runtime = replace(runtime, model=provider.discover_model())
            provider = build_provider(runtime)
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
def stats_overview(subject_id: str | None = None) -> dict:
    return analytics.overview(subject_id=subject_id)


@router.get("/stats/weekly", response_model=WeeklyReport, dependencies=[Depends(limit_history_reads, scope="function")])
def stats_weekly(subject_id: str = Query(min_length=1, max_length=32), weeks_ago: int = Query(0, ge=0, le=52),
                 pair_page: int = Query(1, ge=1, le=2147483647),
                 time_zone: str = Query("Asia/Shanghai", max_length=80, pattern=r"^[A-Za-z0-9_+/-]+$")):
    with db_session() as session:
        return weekly_report(session, subject_id, weeks_ago, time_zone, pair_page=pair_page)
