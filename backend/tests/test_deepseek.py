"""HTTP response validation using an in-memory transport, never a real API."""

from __future__ import annotations

import httpx
import pytest

from app.routers import meta
from app.services.llm import LLMError, LLMRequest
from app.services.llm import deepseek


@pytest.fixture
def provider_response(monkeypatch):
    original_client = httpx.Client

    def configure(content: str, *, status: int = 200):
        def respond(_request):
            return httpx.Response(status, text=content, headers={"Content-Type": "application/json"})

        transport = httpx.MockTransport(respond)
        monkeypatch.setattr(deepseek.httpx, "Client", lambda **kwargs: original_client(transport=transport, **kwargs))
        provider = deepseek.DeepSeekProvider(
            api_key="fake-provider-key", base_url="http://provider.invalid/v1", model="test-model", max_retries=1,
        )
        monkeypatch.setattr(meta, "build_provider", lambda _runtime: provider)
        return provider

    return configure


INVALID_SUCCESS_BODIES = [
    pytest.param("<html>not JSON</html>", id="not-json"),
    pytest.param("null", id="null-body"),
    pytest.param("[]", id="array-body"),
    pytest.param("{}", id="missing-choices"),
    pytest.param('{"choices": {}}', id="non-array-choices"),
    pytest.param('{"choices": []}', id="empty-choices"),
    pytest.param('{"choices": [null]}', id="non-object-choice"),
    pytest.param('{"choices": [{"message": null}]}', id="non-object-message"),
    pytest.param('{"choices": [{"message": {}}]}', id="missing-content"),
    pytest.param('{"choices": [{"message": {"content": null}}]}', id="null-content"),
    pytest.param('{"choices": [{"message": {"content": ""}}]}', id="empty-content"),
    pytest.param('{"choices": [{"message": {"content": " \\n\\t "}}]}', id="blank-content"),
    pytest.param('{"choices": [{"message": {"content": []}}]}', id="array-content"),
    pytest.param('{"choices": [{"message": {"content": {}}}]}', id="object-content"),
    pytest.param('{"choices": [{"message": {"content": 123}}]}', id="number-content"),
]


@pytest.mark.parametrize("content", INVALID_SUCCESS_BODIES)
def test_unusable_http_200_raises_readable_provider_error(provider_response, content):
    provider = provider_response(content)
    with pytest.raises(LLMError, match="模型返回"):
        provider.complete(LLMRequest(purpose="test", system="test", user="test"))


@pytest.mark.parametrize("content", [
    "<html>not JSON</html>",
    '{"choices": [{"message": {"content": ""}}]}',
    '{"choices": [{"message": {"content": " \\n\\t "}}]}',
    '{"choices": [{"message": {"content": []}}]}',
])
def test_connectivity_returns_400_for_unusable_http_200(client, provider_response, content):
    provider_response(content)
    response = client.post("/api/settings/test", json={"provider": "deepseek", "api_key": "fake-form-key"})
    assert response.status_code == 400, response.text
    assert "模型返回" in response.json()["detail"]


def test_provider_accepts_a_nonempty_text_response(provider_response):
    provider = provider_response('{"model": "returned-model", "choices": [{"message": {"content": "{\\"ok\\": true}"}}]}')
    result = provider.complete(LLMRequest(purpose="test", system="test", user="test"))
    assert result.text == '{"ok": true}'
    assert result.model == "returned-model"


def test_provider_discovers_the_first_compatible_model(monkeypatch):
    original_client = httpx.Client
    seen = []

    def respond(request):
        seen.append(request)
        return httpx.Response(200, json={"data": [{"id": "model-from-endpoint"}]})

    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(deepseek.httpx, "Client", lambda **kwargs: original_client(transport=transport, **kwargs))
    provider = deepseek.DeepSeekProvider(
        api_key="fake-provider-key", base_url="http://provider.invalid/v1", model="",
    )

    assert provider.discover_model() == "model-from-endpoint"
    assert str(seen[0].url) == "http://provider.invalid/v1/models"
    assert seen[0].headers["Authorization"] == "Bearer fake-provider-key"


def test_invalid_credentials_keep_readable_401_error(client, provider_response):
    provider_response('{"error": {"message": "fake invalid key"}}', status=401)
    response = client.post("/api/settings/test", json={"provider": "deepseek", "api_key": "fake-form-key"})
    assert response.status_code == 400, response.text
    assert "API Key" in response.json()["detail"]
