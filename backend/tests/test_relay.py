"""Relay compatibility contracts using HTTP requests captured in memory."""

from __future__ import annotations

import json

import httpx
import pytest

from app.db import db_session
from app.models import AppSetting
from app.services.llm import LLMError, LLMRequest
from app.services.llm import deepseek
from app.services.settings_service import LLM_SETTINGS_KEY


KEY = "fake-relay-key"


def _success(model="relay-chat"):
    return httpx.Response(200, json={
        "model": model,
        "choices": [{"message": {"content": '{"ok": true}'}}],
    })


def _request(*, json_mode=True):
    return LLMRequest(
        purpose="relay-test", system="Reply with JSON.", user='Return {"ok": true}.',
        temperature=0, max_tokens=123, json_mode=json_mode,
    )


def _body(request):
    return json.loads(request.content)


@pytest.fixture
def relay_transport(monkeypatch):
    original_client = httpx.Client

    def install(handler, *, base_url="http://relay.invalid/v1", model="relay-chat"):
        seen = []

        def capture(request):
            seen.append(request)
            return handler(request, len(seen))

        transport = httpx.MockTransport(capture)
        monkeypatch.setattr(
            deepseek.httpx, "Client",
            lambda **kwargs: original_client(transport=transport, **kwargs),
        )
        monkeypatch.setattr(deepseek.DeepSeekProvider, "_sleep", staticmethod(lambda _attempt: None))
        provider = deepseek.DeepSeekProvider(
            api_key=KEY, base_url=base_url, model=model, max_retries=1,
        )
        return provider, seen

    return install


@pytest.mark.parametrize("base_url,prefix,query", [
    ("http://relay.invalid", "", ""),
    ("http://relay.invalid/", "", ""),
    ("http://relay.invalid/v1", "/v1", ""),
    ("http://relay.invalid/custom/proxy/v1/", "/custom/proxy/v1", ""),
    ("http://relay.invalid/v1/chat/completions", "/v1", ""),
    ("http://relay.invalid/custom/v1/chat/completions/", "/custom/v1", ""),
    ("http://relay.invalid/v1?tenant=learn&route=chat", "/v1", "?tenant=learn&route=chat"),
    ("http://relay.invalid/custom/v1/chat/completions/?tenant=learn", "/custom/v1", "?tenant=learn"),
])
def test_relay_preserves_endpoint_prefix_and_query(relay_transport, base_url, prefix, query):
    def respond(request, _number):
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "relay-chat"}]})
        return _success()

    provider, seen = relay_transport(respond, base_url=base_url)
    assert provider.discover_model() == "relay-chat"
    assert provider.complete(_request()).text == '{"ok": true}'
    assert [(request.method, str(request.url)) for request in seen] == [
        ("GET", f"http://relay.invalid{prefix}/models{query}"),
        ("POST", f"http://relay.invalid{prefix}/chat/completions{query}"),
    ]
    assert all(request.headers["Authorization"] == f"Bearer {KEY}" for request in seen)
    assert _body(seen[1])["model"] == "relay-chat"


@pytest.mark.parametrize("models,expected", [
    ([
        {"id": "text-embedding-3-small"}, {"id": "whisper-1"},
        {"id": "gpt-image-1"}, {"id": "gpt-4o-mini-audio-preview"},
        {"id": "custom-chat"}, {"id": "openai/gpt-4o-mini"},
    ], "openai/gpt-4o-mini"),
    ([{"id": "gpt-4o"}, {"id": "provider/gpt-4.1-mini"}, {"id": "gpt-4o-mini"}], "gpt-4o-mini"),
    ([{"id": "unknown-alias"}, {"id": "relay/DeepSeek-Chat"}], "relay/DeepSeek-Chat"),
    ([None, {}, {"id": ""}, {"id": "   "}, {"id": 4}, {"id": "  Acme/chat-proxy-v2  "}], "Acme/chat-proxy-v2"),
    ([{"id": "rerank-v3"}, {"id": "qwen2.5-vl-72b-instruct"}], "qwen2.5-vl-72b-instruct"),
])
def test_relay_discovery_selects_chat_model_and_keeps_original_alias(relay_transport, models, expected):
    provider, seen = relay_transport(
        lambda _request, _number: httpx.Response(200, json={"data": models}), model="",
    )
    assert provider.discover_model() == expected
    assert len(seen) == 1


def test_relay_discovery_rejects_a_list_of_only_specialized_models(relay_transport):
    models = [
        "text-embedding-3-small", "rerank-v3", "tts-1", "whisper-1", "dall-e-3",
        "gpt-image-1", "gpt-4o-audio-preview", "gpt-4o-realtime-preview", "sora-2",
    ]
    provider, seen = relay_transport(lambda _request, _number: httpx.Response(
        200, json={"data": [{"id": model} for model in models]},
    ), model="")
    with pytest.raises(LLMError, match="聊天模型.*高级设置"):
        provider.discover_model()
    assert len(seen) == 1


@pytest.mark.parametrize("status", [400, 422])
@pytest.mark.parametrize("error", [
    {"param": "response_format", "message": "This parameter is not supported", "code": "unsupported_parameter"},
    {"message": "Unrecognized request argument: response_format"},
])
def test_explicit_json_mode_rejection_retries_once_without_changing_other_fields(relay_transport, status, error):
    def respond(_request, number):
        return httpx.Response(status, json={"error": error}) if number == 1 else _success()

    provider, seen = relay_transport(respond)
    original = _request()
    assert provider.complete(original).text == '{"ok": true}'
    assert len(seen) == 2, "the compatibility retry must work even with max_retries=1"
    first, second = map(_body, seen)
    assert first.pop("response_format") == {"type": "json_object"}
    assert first == second
    assert second["temperature"] == 0
    assert second["max_tokens"] == 123
    assert original.json_mode is True
    assert seen[0].url == seen[1].url
    assert seen[0].headers["Authorization"] == seen[1].headers["Authorization"] == f"Bearer {KEY}"


@pytest.mark.parametrize("status", [400, 422])
def test_repeated_json_mode_rejection_does_not_loop(relay_transport, status):
    provider, seen = relay_transport(lambda _request, _number: httpx.Response(status, json={
        "error": {"param": "response_format", "message": "Unsupported parameter"},
    }))
    with pytest.raises(LLMError, match=f"HTTP {status}"):
        provider.complete(_request())
    assert len(seen) == 2
    assert "response_format" in _body(seen[0])
    assert "response_format" not in _body(seen[1])


@pytest.mark.parametrize("status,error,expected", [
    (401, {"param": "response_format", "message": "Unsupported parameter; invalid API key"}, "API Key"),
    (403, {"param": "response_format", "message": "Unsupported parameter; forbidden key"}, "API Key"),
    (402, {"param": "response_format", "message": "Unsupported parameter; insufficient quota"}, "余额"),
    (429, {"message": "Rate limit reached for response_format"}, "重试"),
    (400, {"param": "model", "message": "Unknown model in response_format request"}, "Unknown model"),
    (400, {"code": "model_not_found", "message": "Unknown model alias in response_format request"}, "Unknown model"),
    (400, {"message": "Unknown model alias in response_format request"}, "Unknown model"),
    (400, {"message": "Unsupported model for response_format request"}, "Unsupported model"),
    (422, {"param": "temperature", "message": "Unsupported temperature with response_format"}, "temperature"),
    (400, {"param": "response_format", "message": "Invalid value json_object; allowed values are text"}, "Invalid value"),
    (400, {"param": "messages", "message": "messages must contain the word json to use response_format"}, "messages"),
])
def test_unrelated_failures_keep_their_error_and_do_not_disable_json_mode(relay_transport, status, error, expected):
    provider, seen = relay_transport(
        lambda _request, _number: httpx.Response(status, json={"error": error}),
    )
    with pytest.raises(LLMError, match=expected):
        provider.complete(_request())
    assert len(seen) == 1
    assert "response_format" in _body(seen[0])


def test_a_later_request_still_uses_json_mode_after_one_call_falls_back(relay_transport):
    def respond(_request, number):
        if number == 1:
            return httpx.Response(400, json={
                "error": {"param": "response_format", "message": "Unsupported parameter"},
            })
        return _success()

    provider, seen = relay_transport(respond)
    provider.complete(_request())
    provider.complete(_request())
    assert len(seen) == 3
    assert ["response_format" in _body(request) for request in seen] == [True, False, True]


def test_a_plain_text_request_never_retries_a_json_mode_rejection(relay_transport):
    provider, seen = relay_transport(lambda _request, _number: httpx.Response(400, json={
        "error": {"param": "response_format", "message": "Unsupported parameter"},
    }))
    with pytest.raises(LLMError, match="HTTP 400"):
        provider.complete(_request(json_mode=False))
    assert len(seen) == 1
    assert "response_format" not in _body(seen[0])


def _saved_settings():
    with db_session() as session:
        row = session.get(AppSetting, LLM_SETTINGS_KEY)
        return dict(row.value_json or {}) if row is not None else None


def test_settings_preview_discovers_and_calls_relay_without_persisting(client, relay_transport):
    def respond(request, number):
        if request.method == "GET":
            return httpx.Response(200, json={"data": [
                {"id": "text-embedding-3-small"}, {"id": "relay/gpt-4o-mini"},
            ]})
        if number == 2:
            return httpx.Response(422, json={
                "error": {"param": "response_format", "message": "This parameter is not supported"},
            })
        return _success("relay/gpt-4o-mini")

    _, seen = relay_transport(respond)
    before = _saved_settings()
    response = client.post("/api/settings/test", json={
        "provider": "deepseek", "api_key": KEY, "model": "",
        "base_url": "http://relay.invalid/custom/v1/chat/completions/?tenant=learn",
    })
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True
    assert response.json()["model"] == "relay/gpt-4o-mini"
    assert [(request.method, str(request.url)) for request in seen] == [
        ("GET", "http://relay.invalid/custom/v1/models?tenant=learn"),
        ("POST", "http://relay.invalid/custom/v1/chat/completions?tenant=learn"),
        ("POST", "http://relay.invalid/custom/v1/chat/completions?tenant=learn"),
    ]
    assert all(_body(request)["model"] == "relay/gpt-4o-mini" for request in seen[1:])
    assert _saved_settings() == before
