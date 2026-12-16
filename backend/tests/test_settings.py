"""Runtime setting precedence and connectivity tests without external requests."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.config import get_settings
from app.db import db_session
from app.models import AppSetting
from app.routers import meta
from app.services.llm import LLMError, LLMResult
from app.services.settings_service import LLM_SETTINGS_KEY, load_runtime_llm


def _stored_overrides() -> dict | None:
    with db_session() as session:
        row = session.get(AppSetting, LLM_SETTINGS_KEY)
        return dict(row.value_json or {}) if row is not None else None


@pytest.fixture(autouse=True)
def isolated_model_settings(client, monkeypatch):
    """Keep shared test data unchanged and prohibit real provider requests."""
    previous = _stored_overrides()
    with db_session() as session:
        row = session.get(AppSetting, LLM_SETTINGS_KEY)
        if row is not None:
            session.delete(row)
    settings = get_settings()
    monkeypatch.setattr(settings, "llm_provider", "auto")
    monkeypatch.setattr(settings, "deepseek_api_key", "fake-environment-key-for-tests")
    monkeypatch.setattr(settings, "deepseek_model", "environment-model")
    monkeypatch.setattr(settings, "deepseek_base_url", "http://127.0.0.1:11434/v1")
    runtimes = []

    def fake_provider(runtime):
        runtimes.append(runtime)
        return SimpleNamespace(
            name=runtime.provider,
            discover_model=lambda: "detected-model",
            complete=lambda _request: LLMResult(
                text='{"ok": true}', provider=runtime.provider,
                model=runtime.model or "detected-model", latency_ms=3,
            ),
        )

    monkeypatch.setattr(meta, "build_provider", fake_provider)
    yield runtimes
    with db_session() as session:
        row = session.get(AppSetting, LLM_SETTINGS_KEY)
        if previous is None:
            if row is not None:
                session.delete(row)
        elif row is None:
            session.add(AppSetting(key=LLM_SETTINGS_KEY, value_json=previous))
        else:
            row.value_json = previous


def test_zero_temperature_survives_save_and_reload(client):
    response = client.put("/api/settings", json={"temperature": 0})
    assert response.status_code == 200, response.text
    assert response.json()["temperature"] == 0
    assert client.get("/api/settings").json()["temperature"] == 0
    assert load_runtime_llm().temperature == 0
    assert _stored_overrides()["temperature"] == 0


def test_omitted_key_uses_environment_until_explicitly_overridden(client):
    assert load_runtime_llm().api_key == "fake-environment-key-for-tests"
    assert client.put("/api/settings", json={"model": "database-model"}).status_code == 200
    assert "api_key" not in _stored_overrides()
    assert load_runtime_llm().api_key == "fake-environment-key-for-tests"
    assert client.put("/api/settings", json={"api_key": "fake-database-key"}).status_code == 200
    assert client.put("/api/settings", json={"temperature": 0.7}).status_code == 200
    assert load_runtime_llm().api_key == "fake-database-key"


@pytest.mark.parametrize("clear_value", ["", "   ", "__clear__", " - "])
def test_explicitly_cleared_key_does_not_reappear_from_environment(client, clear_value):
    response = client.put("/api/settings", json={"api_key": clear_value})
    assert response.status_code == 200, response.text
    assert response.json()["api_key_set"] is False
    assert response.json()["api_key_masked"] == ""
    assert response.json()["offline"] is True
    assert _stored_overrides()["api_key"] == ""
    assert load_runtime_llm().api_key == ""
    # Saving another field must preserve the explicit clear as well.
    assert client.put("/api/settings", json={"model": "still-cleared"}).status_code == 200
    assert client.get("/api/settings").json()["api_key_set"] is False


def test_model_endpoint_and_key_are_trimmed_before_persistence(client):
    response = client.put("/api/settings", json={
        "model": "  compatible-local-model  ",
        "base_url": "  http://localhost:11434/v1  ",
        "api_key": "  fake-manual-key  ",
    })
    assert response.status_code == 200, response.text
    assert response.json()["model"] == "compatible-local-model"
    assert response.json()["base_url"] == "http://localhost:11434/v1"
    assert _stored_overrides() == {
        "model": "compatible-local-model", "base_url": "http://localhost:11434/v1",
        "api_key": "fake-manual-key",
    }


def test_blank_model_is_discovered_before_saving_endpoint_and_key(client):
    response = client.put("/api/settings", json={
        "model": "", "base_url": "http://localhost:12345/v1", "api_key": "fake-database-key",
    })
    assert response.status_code == 200, response.text
    assert response.json()["model"] == "detected-model"
    assert _stored_overrides()["model"] == "detected-model"


@pytest.mark.parametrize("saved", [False, True])
def test_connectivity_can_preview_unsaved_form_without_persisting(client, isolated_model_settings, saved):
    if saved:
        assert client.put("/api/settings", json={
            "provider": "mock", "model": "saved-model", "api_key": "fake-saved-key", "temperature": 0.6,
        }).status_code == 200
    before = _stored_overrides()
    response = client.post("/api/settings/test", json={
        "provider": "deepseek", "model": "  preview-model  ",
        "base_url": "  http://localhost:12345/custom/v1  ",
        "api_key": "  fake-preview-key  ", "temperature": 0,
    })
    assert response.status_code == 200, response.text
    assert response.json()["provider"] == "deepseek"
    assert response.json()["model"] == "preview-model"
    runtime = isolated_model_settings[-1]
    assert runtime.api_key == "fake-preview-key"
    assert runtime.model == "preview-model"
    assert runtime.base_url == "http://localhost:12345/custom/v1"
    assert runtime.temperature == 0
    assert _stored_overrides() == before


def test_connectivity_discovers_model_when_the_form_leaves_it_blank(client):
    before = _stored_overrides()
    response = client.post("/api/settings/test", json={
        "model": "", "base_url": "http://localhost:12345/v1", "api_key": "fake-preview-key",
    })
    assert response.status_code == 200, response.text
    assert response.json()["model"] == "detected-model"
    assert _stored_overrides() == before


def test_preview_omitting_key_preserves_saved_key(client, isolated_model_settings):
    assert client.put("/api/settings", json={"api_key": "fake-saved-key"}).status_code == 200
    before = _stored_overrides()
    response = client.post("/api/settings/test", json={"model": "preview-only"})
    assert response.status_code == 200, response.text
    assert isolated_model_settings[-1].api_key == "fake-saved-key"
    assert isolated_model_settings[-1].model == "preview-only"
    assert _stored_overrides() == before


@pytest.mark.parametrize("clear_value", ["", "__clear__", "-"])
def test_preview_clear_does_not_use_environment_or_erase_saved_key(client, isolated_model_settings, clear_value):
    assert client.put("/api/settings", json={"api_key": "fake-saved-key"}).status_code == 200
    before = _stored_overrides()
    response = client.post("/api/settings/test", json={"api_key": clear_value})
    assert response.status_code == 200, response.text
    assert response.json()["provider"] == "mock"
    assert isolated_model_settings[-1].api_key == ""
    assert _stored_overrides() == before


@pytest.mark.parametrize("body", [None, {}])
def test_connectivity_without_form_keeps_saved_configuration_compatible(client, isolated_model_settings, body):
    assert client.put("/api/settings", json={
        "model": "saved-model", "api_key": "fake-saved-key", "temperature": 0.8,
    }).status_code == 200
    before = _stored_overrides()
    response = client.post("/api/settings/test", **({"json": body} if body is not None else {}))
    assert response.status_code == 200, response.text
    assert isolated_model_settings[-1].model == "saved-model"
    assert isolated_model_settings[-1].api_key == "fake-saved-key"
    assert _stored_overrides() == before


@pytest.mark.parametrize("method,path", [("put", "/api/settings"), ("post", "/api/settings/test")])
@pytest.mark.parametrize("invalid", [
    {"base_url": ""}, {"base_url": "  "},
    {"base_url": "not-a-url"}, {"base_url": "ftp://localhost/v1"},
    {"base_url": "http://"}, {"base_url": "http:/localhost/v1"},
    {"base_url": "https://bad host/v1"}, {"base_url": "http://localhost:99999/v1"},
])
def test_invalid_form_returns_422_without_mutating_saved_config(client, isolated_model_settings, method, path, invalid):
    assert client.put("/api/settings", json={"model": "saved-model"}).status_code == 200
    before = _stored_overrides()
    response = getattr(client, method)(path, json={"api_key": "fake-unsaved-key", **invalid})
    assert response.status_code == 422, response.text
    assert _stored_overrides() == before
    assert not isolated_model_settings, "invalid input must fail before contacting any provider"


def test_failed_preview_does_not_change_saved_configuration(client, monkeypatch):
    assert client.put("/api/settings", json={"model": "saved-model"}).status_code == 200
    before = _stored_overrides()

    def unavailable(_request):
        raise LLMError("fake connectivity failure")

    monkeypatch.setattr(meta, "build_provider", lambda _runtime: SimpleNamespace(name="deepseek", complete=unavailable))
    response = client.post("/api/settings/test", json={"model": "unsaved-model"})
    assert response.status_code == 400, response.text
    assert "fake connectivity failure" in response.json()["detail"]
    assert _stored_overrides() == before
