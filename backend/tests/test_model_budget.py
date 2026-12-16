from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Event

import httpx
import pytest
from sqlalchemy import delete

from app.config import get_settings
from app.db import db_session
from app.models import AppSetting
from app.services.llm import LLMError, LLMRequest, budget, deepseek


@pytest.fixture
def limits(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_daily_calls", 3)
    monkeypatch.setattr(settings, "llm_daily_output_tokens", 100)
    monkeypatch.setattr(settings, "llm_max_inflight", 12)
    monkeypatch.setattr(deepseek, "model_budget", budget.ModelBudget())
    monkeypatch.setattr(deepseek.DeepSeekProvider, "_sleep", staticmethod(lambda _: None))
    yield settings
    with db_session() as session:
        session.execute(delete(AppSetting).where(AppSetting.key == budget.DAILY_KEY))


def install(monkeypatch, handler, attempts=1):
    original = httpx.Client
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(httpx, "Client", lambda **kw: original(transport=transport, **kw))
    return deepseek.DeepSeekProvider(api_key="unused", base_url="https://provider.invalid", max_retries=attempts)


def request():
    return LLMRequest(purpose="budget-test", system="offline", user="offline", max_tokens=25)


def success(_req):
    return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}], "usage": {"total_tokens": 27}})


def test_concurrent_daily_reservations_survive_fresh_budget_and_roll_utc_day(limits, monkeypatch):
    monkeypatch.setattr(budget, "utcnow", lambda: datetime(2026, 12, 15, 23, 59))
    provider = install(monkeypatch, success)

    def complete(_):
        try:
            return provider.complete(request()).text
        except LLMError as exc:
            return str(exc)

    with ThreadPoolExecutor(10) as pool:
        results = list(pool.map(complete, range(10)))
    assert results.count("ok") == 3 and sum("次数已用完" in result for result in results) == 7
    snapshot = deepseek.model_budget.snapshot()
    assert snapshot["attempts"] == 3 and snapshot["reported_tokens"] == 81 and not snapshot["unknown_usage"]
    monkeypatch.setattr(deepseek, "model_budget", budget.ModelBudget())
    assert "次数已用完" in complete(0)
    monkeypatch.setattr(budget, "utcnow", lambda: datetime(2026, 12, 16))
    assert complete(0) == "ok"


def test_compatibility_retry_and_network_failure_consume_requested_output(limits, monkeypatch):
    limits.llm_daily_output_tokens = 50
    seen = []
    def respond(req):
        seen.append(req)
        if len(seen) == 1:
            return httpx.Response(400, json={"error": {"param": "response_format", "message": "Unsupported parameter"}})
        raise httpx.ReadTimeout("offline")
    provider = install(monkeypatch, respond, attempts=3)
    with pytest.raises(LLMError, match="输出额度不足"):
        provider.complete(request())
    snapshot = deepseek.model_budget.snapshot()
    assert snapshot["unknown_usage"] == len(seen) == 2
    assert snapshot["reported_tokens"] is None and snapshot["active"] == 0
    rows = deepseek.model_budget.activity.snapshot()
    assert len(rows) == 1 and rows[0]["samples"] == rows[0]["failed"] == rows[0]["unknown_usage"] == 2
    assert rows[0]["purpose"] == "other" and "budget-test" not in str(rows)


def test_usage_groups_hide_identifiers_and_keep_unknown_cost_separate(limits, monkeypatch):
    from app.tenancy import tenant_scope

    limits.llm_daily_calls = limits.llm_daily_output_tokens = 0
    provider = install(monkeypatch, success)
    provider.model = "private-model-name"
    req = request()
    req.purpose = "generate_exam:private-suffix"
    for owner in ("a" * 32, "b" * 32, "b" * 32):
        with tenant_scope(owner):
            provider.complete(req)
    rows = deepseek.model_budget.activity.snapshot()
    assert len(rows) == 2 and len({r["account"] for r in rows}) == 2
    assert len({r["model"] for r in rows}) == 1
    assert sorted(r["reported_tokens"] for r in rows) == [27, 54]
    assert all(r["purpose"] == "generate_exam" and not r["unknown_usage"] for r in rows)
    assert not any(raw in str(rows) for raw in ("a" * 32, "b" * 32, "offline", "private", "provider.invalid"))


def test_slow_response_releases_concurrency_and_stops_retry(limits, monkeypatch):
    limits.llm_max_inflight = 1
    started, release = Event(), Event()
    clock = [10.0]
    monkeypatch.setattr(budget, "monotonic", lambda: clock[0])
    def slow(req):
        started.set()
        assert release.wait(5)
        clock[0] += limits.llm_retry_budget_sec + 1
        return success(req)
    provider = install(monkeypatch, slow, attempts=3)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(provider.complete, request())
        try:
            assert started.wait(3)
            with pytest.raises(LLMError, match="并发已满"):
                provider.discover_model()
            with pytest.raises(LLMError, match="并发已满"):
                provider.complete(request())
        finally:
            release.set()
        with pytest.raises(LLMError, match="重试时间预算"):
            future.result()
    snapshot = deepseek.model_budget.snapshot()
    assert snapshot["active"] == 0 and snapshot["busy"] == 2 and snapshot["attempts"] == 1


def test_short_budget_stops_before_backoff(limits, monkeypatch):
    limits.llm_retry_budget_sec = 1
    provider = install(monkeypatch, lambda req: httpx.Response(503), attempts=3)
    with pytest.raises(LLMError, match="时间预算不足"):
        provider.complete(request())
    assert deepseek.model_budget.snapshot()["attempts"] == 1


def test_budget_database_failure_never_sends_request(limits, monkeypatch):
    def unavailable():
        raise RuntimeError("private")
    monkeypatch.setattr(budget, "db_session", unavailable)
    provider = install(monkeypatch, lambda req: pytest.fail("unexpected model call"))
    with pytest.raises(LLMError, match="无法核对") as error:
        provider.complete(request())
    assert "private" not in str(error.value)
    assert not deepseek.model_budget.snapshot()["active"]
