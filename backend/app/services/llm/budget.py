"""Bound online HTTP attempts independently of the number of learning jobs."""

from contextlib import contextmanager
from threading import Lock
from time import monotonic

from sqlalchemy import update

from ...capacity import ActivityWindow
from ...config import get_settings
from ...db import db_session
from ...job_context import JobLeaseLost
from ...models import AppSetting, utcnow
from .base import LLMError

DAILY_KEY = "online_model_daily"


def new_deadline() -> float:
    return monotonic() + get_settings().llm_retry_budget_sec


def remaining(deadline: float) -> float:
    seconds = deadline - monotonic()
    if seconds <= 0:
        raise LLMError("模型调用已超过重试时间预算，请稍后重试")
    return seconds


def _reserve(tokens: int, deadline: float) -> None:
    settings = get_settings()
    if not (settings.llm_daily_calls or settings.llm_daily_output_tokens):
        return
    try:
        with db_session() as session:
            # Serialize the first insert too. Never hold this lock over the network.
            session.execute(update(AppSetting).where(AppSetting.key == DAILY_KEY).values(key=AppSetting.key))
            row = session.get(AppSetting, DAILY_KEY)
            day = utcnow().date().isoformat()
            calls = requested = 0
            if row is not None:
                saved = row.value_json
                if saved["day"] == day:
                    calls, requested = saved["calls"], saved["requested"]
                    if any(type(n) is not int or n < 0 for n in (calls, requested)):
                        raise ValueError("Invalid counter")
            if settings.llm_daily_calls and calls >= settings.llm_daily_calls:
                raise LLMError("当前账号今日模型调用次数已用完，UTC 零点重置")
            if settings.llm_daily_output_tokens and requested + tokens > settings.llm_daily_output_tokens:
                raise LLMError("当前账号今日模型输出额度不足，UTC 零点重置")
            remaining(deadline)
            if row is None:
                row = AppSetting(key=DAILY_KEY)
                session.add(row)
            row.value_json = {"day": day, "calls": calls + 1, "requested": requested + tokens}
    except (LLMError, JobLeaseLost):
        raise
    except Exception as exc:
        raise LLMError("无法核对模型调用额度，已停止本次请求") from exc


class ModelBudget:
    def __init__(self):
        self._lock = Lock()
        self._active = self._busy = self._started = 0
        self._reported = self._tokens = 0
        self.activity = ActivityWindow()

    @contextmanager
    def attempt(self, deadline: float, tokens: int | None = None):
        remaining(deadline)
        with self._lock:
            if self._active >= get_settings().llm_max_inflight:
                self._busy += 1
                raise LLMError("模型并发已满，请稍后重试")
            self._active += 1
        try:
            if tokens is not None:
                if type(tokens) is not int or tokens <= 0:
                    raise LLMError("模型输出长度必须为正整数")
                _reserve(tokens, deadline)
                with self._lock:
                    self._started += 1
            yield remaining(deadline)
        finally:
            with self._lock:
                self._active -= 1

    def record_response(self, purpose: str, model: str, duration: float, failed: bool, usage) -> None:
        total = usage.get("total_tokens") if isinstance(usage, dict) else None
        if type(total) is int and 0 <= total <= 2**31 - 1:
            with self._lock:
                self._reported += 1
                self._tokens += total
        else:
            total = None
        self.activity.record(purpose, duration, failed, model=model, tokens=total)

    def snapshot(self):
        settings = get_settings()
        with self._lock:
            return {"active": self._active, "limit": settings.llm_max_inflight, "busy": self._busy,
                    "attempts": self._started, "unknown_usage": self._started - self._reported,
                    "reported_tokens": self._tokens if self._reported else None,
                    "daily_calls": settings.llm_daily_calls, "daily_output_tokens": settings.llm_daily_output_tokens,
                    "retry_budget_sec": settings.llm_retry_budget_sec}


model_budget = ModelBudget()
