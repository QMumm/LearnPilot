"""Bound real HTTPX streams before buffering untrusted model responses."""

import gzip
import json
import zlib

import httpx
import pytest

from app.services.llm import LLMError, LLMRequest, deepseek


class TrackedStream(httpx.SyncByteStream):
    def __init__(self, chunks):
        self.chunks = chunks
        self.reads = 0
        self.closed = False

    def __iter__(self):
        for chunk in self.chunks:
            self.reads += 1
            yield chunk

    def close(self):
        self.closed = True


@pytest.fixture
def transport(monkeypatch):
    original_client = httpx.Client
    seen = []
    monkeypatch.setattr(deepseek, "MAX_RESPONSE_BYTES", 1024, raising=False)
    monkeypatch.setattr(deepseek.DeepSeekProvider, "_sleep", staticmethod(lambda _attempt: None))

    def install(handler):
        def capture(request):
            seen.append(request)
            return handler(request)

        mocked = httpx.MockTransport(capture)
        monkeypatch.setattr(deepseek.httpx, "Client", lambda **kwargs: original_client(transport=mocked, **kwargs))
        provider = deepseek.DeepSeekProvider(api_key="private-key", base_url="https://model.invalid/v1", model="test-model", max_retries=3)
        return provider, seen

    return install


def _call(provider, operation):
    if operation == "models":
        return provider.discover_model()
    return provider.complete(LLMRequest(purpose="test", system="test", user="test"))


@pytest.mark.parametrize("operation,status", [("models", 200), ("models", 500), ("chat", 200), ("chat", 429)])
@pytest.mark.parametrize("length", [None, "1", "9999"])
def test_oversized_plain_stream_stops_before_consuming_tail(transport, operation, status, length):
    stream = TrackedStream([b"x" * 512, b"x" * 513, b"private-key must never be read"])
    headers = {} if length is None else {"Content-Length": length}
    provider, seen = transport(lambda _request: httpx.Response(status, stream=stream, headers=headers))
    with pytest.raises(LLMError, match="响应.*上限") as error:
        _call(provider, operation)
    assert "private-key" not in str(error.value)
    assert stream.closed and stream.reads <= 2
    if length == "9999":
        assert stream.reads == 0
    assert len(seen) == 1, "Over-budget bodies must not cause costly repeated requests"


@pytest.mark.parametrize("encoding,compress", [("gzip", gzip.compress), ("deflate", zlib.compress)])
@pytest.mark.parametrize("operation,status", [("models", 200), ("chat", 200), ("chat", 500)])
def test_compressed_stream_budget_counts_decoded_bytes(transport, encoding, compress, operation, status):
    encoded = compress(b"x" * 4096)
    assert len(encoded) < 1024
    stream = TrackedStream([encoded, b"unread tail"])
    provider, seen = transport(lambda _request: httpx.Response(status, stream=stream, headers={
        "Content-Encoding": encoding, "Content-Length": str(len(encoded)),
    }))
    with pytest.raises(LLMError, match="响应.*上限"):
        _call(provider, operation)
    assert stream.closed and stream.reads == 1
    assert len(seen) == 1


@pytest.mark.parametrize("encoding,compress", [
    ("gzip", gzip.compress), ("deflate", zlib.compress),
    ("deflate", lambda body: zlib.compress(body)[2:-4]),
])
@pytest.mark.parametrize("operation", ["models", "chat"])
def test_small_compressed_streams_keep_compatible_results(transport, encoding, compress, operation):
    payload = {"data": [{"id": "test-model"}]} if operation == "models" else {"choices": [{"message": {"content": "OK"}}]}
    encoded = compress(json.dumps(payload).encode())
    stream = TrackedStream([encoded[:1], encoded[1:]])
    provider, seen = transport(lambda _request: httpx.Response(200, stream=stream, headers={"Content-Encoding": encoding}))
    result = _call(provider, operation)
    assert (result if operation == "models" else result.text) == ("test-model" if operation == "models" else "OK")
    assert stream.closed
    assert seen[0].headers["Accept-Encoding"] == "gzip, deflate"


def test_json_mode_fallback_response_has_the_same_budget(transport):
    responses = [
        httpx.Response(400, json={"error": {"param": "response_format", "message": "Unsupported parameter"}}),
        httpx.Response(200, stream=TrackedStream([b"x" * 1025, b"unread tail"])),
    ]
    provider, seen = transport(lambda _request: responses[len(seen) - 1])
    with pytest.raises(LLMError, match="响应.*上限"):
        _call(provider, "chat")
    assert len(seen) == 2


@pytest.mark.parametrize("encoding", ["identity", "gzip", "deflate"])
def test_exact_decoded_budget_is_accepted(transport, encoding):
    payload = b'{"data":[{"id":"test-model"}]}'
    payload += b" " * (1024 - len(payload))
    encoded = {"identity": lambda x: x, "gzip": gzip.compress, "deflate": zlib.compress}[encoding](payload)
    stream = TrackedStream([encoded])
    provider, _seen = transport(lambda _request: httpx.Response(200, stream=stream, headers={"Content-Encoding": encoding}))
    assert provider.discover_model() == "test-model"
    assert stream.closed


def test_concatenated_gzip_members_share_the_decoded_budget(transport):
    stream = TrackedStream([gzip.compress(b"x" * 512) + gzip.compress(b"x" * 513), b"unread tail"])
    provider, seen = transport(lambda _request: httpx.Response(200, stream=stream, headers={"Content-Encoding": "gzip"}))
    with pytest.raises(LLMError, match="响应.*上限"):
        provider.discover_model()
    assert stream.closed and stream.reads == 1 and len(seen) == 1


def test_small_concatenated_gzip_members_are_supported(transport):
    payload = b'{"data":[{"id":"test-model"}]}'
    stream = TrackedStream([gzip.compress(payload[:7]), gzip.compress(payload[7:])])
    provider, _seen = transport(lambda _request: httpx.Response(200, stream=stream, headers={"Content-Encoding": "gzip"}))
    assert provider.discover_model() == "test-model"
    assert stream.closed


@pytest.mark.parametrize("encoding", ["br", "gzip, gzip"])
def test_unnegotiated_encodings_are_rejected_without_reading(transport, encoding):
    stream = TrackedStream([b"unread body"])
    provider, seen = transport(lambda _request: httpx.Response(200, stream=stream, headers={"Content-Encoding": encoding}))
    with pytest.raises(LLMError, match="压缩编码"):
        provider.discover_model()
    assert stream.closed and stream.reads == 0 and len(seen) == 1


def test_truncated_gzip_is_rejected_and_stream_closed(transport):
    stream = TrackedStream([gzip.compress(b'{"data":[{"id":"test-model"}]}')[:-8]])
    provider, _seen = transport(lambda _request: httpx.Response(200, stream=stream, headers={"Content-Encoding": "gzip"}))
    with pytest.raises(LLMError, match="Incomplete compressed"):
        provider.discover_model()
    assert stream.closed


@pytest.mark.parametrize("status", [200, 401])
def test_connectivity_api_reports_safe_size_error_without_exposing_upstream(client, transport, monkeypatch, status):
    from app.routers import meta

    stream = TrackedStream([b"private-key\n" + b"x" * 1024, b"unread tail"])
    provider, seen = transport(lambda _request: httpx.Response(status, stream=stream))
    monkeypatch.setattr(meta, "build_provider", lambda _runtime: provider)
    response = client.post("/api/settings/test", json={"provider": "deepseek", "api_key": "private-form-key"})
    assert response.status_code == 400
    assert "响应" in response.json()["detail"] and "上限" in response.json()["detail"]
    assert "private-key" not in response.text and "private-form-key" not in response.text
    assert stream.closed and stream.reads == 1 and len(seen) == 1
