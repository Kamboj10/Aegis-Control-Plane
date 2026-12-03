"""Transport-level tests for the real Ollama and cloud HTTP clients.

The gateway tests replace these clients with in-memory fakes; this module keeps
the production HTTP code honest by driving it through ``httpx.MockTransport``.
"""

from __future__ import annotations

import json

import httpx
import pytest

from app.errors import ProviderError
from app.telemetry.cloud import CloudClient
from app.telemetry.ollama import OllamaClient


def _ollama(handler) -> OllamaClient:
    client = OllamaClient("http://ollama.test", default_model="llama3.1")
    client._client = httpx.AsyncClient(
        base_url="http://ollama.test", transport=httpx.MockTransport(handler)
    )
    return client


def _cloud(handler, api_key: str = "master-key") -> CloudClient:
    client = CloudClient("http://cloud.test/v1", api_key, default_model="gpt-4o-mini")
    client._client = httpx.AsyncClient(
        base_url="http://cloud.test/v1", transport=httpx.MockTransport(handler)
    )
    return client


# ------------------------------------------------------------------- ollama
async def test_ollama_health_reports_version() -> None:
    client = _ollama(lambda request: httpx.Response(200, json={"version": "0.5.0"}))
    result = await client.health()
    assert result["healthy"] is True
    assert result["version"] == "0.5.0"
    assert result["latency_ms"] >= 0.0
    await client._client.aclose()


async def test_ollama_health_reports_unreachable() -> None:
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    client = _ollama(handler)
    result = await client.health()
    assert result["healthy"] is False
    assert "unreachable" in result["detail"]
    await client._client.aclose()


async def test_ollama_list_models_success_and_failure() -> None:
    client = _ollama(lambda request: httpx.Response(200, json={"models": [{"name": "llama3.1"}]}))
    models = await client.list_models()
    assert models == [{"name": "llama3.1"}]
    await client._client.aclose()

    def handler(request):
        return httpx.Response(500, text="boom")

    broken = _ollama(handler)
    with pytest.raises(ProviderError) as excinfo:
        await broken.list_models()
    assert excinfo.value.provider == "local"
    assert excinfo.value.status_code == 503
    await broken._client.aclose()


async def test_ollama_show_model_handles_success_and_error() -> None:
    client = _ollama(lambda request: httpx.Response(200, json={"details": {"family": "llama"}}))
    assert (await client.show_model("llama3.1"))["details"]["family"] == "llama"
    await client._client.aclose()

    def handler(request):
        return httpx.Response(404, json={"error": "not found"})

    missing = _ollama(handler)
    assert await missing.show_model("nope") is None
    await missing._client.aclose()


async def test_ollama_chat_normalizes_and_reports_errors() -> None:
    client = _ollama(
        lambda request: httpx.Response(
            200, json={"message": {"role": "assistant", "content": "hi"}, "done": True}
        )
    )
    result = await client.chat({"model": "llama3.1", "messages": [{"role": "user", "content": "yo"}]})
    assert result["message"]["content"] == "hi"
    await client._client.aclose()

    def status_handler(request):
        return httpx.Response(429, json={"error": "slow down"})

    throttled = _ollama(status_handler)
    with pytest.raises(ProviderError) as excinfo:
        await throttled.chat({"messages": [{"role": "user", "content": "yo"}]})
    assert "429" in excinfo.value.message
    assert "slow down" in excinfo.value.message
    await throttled._client.aclose()


async def test_ollama_chat_rejects_non_object_payload() -> None:
    client = _ollama(lambda request: httpx.Response(200, json=["not", "a", "dict"]))
    with pytest.raises(ProviderError) as excinfo:
        await client.chat({"messages": []})
    assert excinfo.value.status_code == 502
    await client._client.aclose()


async def test_ollama_stream_yields_chunks_and_skips_noise() -> None:
    body = "\n".join(
        [
            json.dumps({"message": {"content": "Hel"}, "done": False}),
            "",
            "not-json",
            json.dumps({"message": {"content": "lo"}, "done": True}),
        ]
    )
    client = _ollama(lambda request: httpx.Response(200, text=body))
    chunks = [chunk async for chunk in client.stream_chat({"messages": []})]
    assert [chunk["message"]["content"] for chunk in chunks] == ["Hel", "lo"]
    await client._client.aclose()


async def test_ollama_stream_raises_on_error_status() -> None:
    client = _ollama(lambda request: httpx.Response(503, text="daemon unavailable"))
    with pytest.raises(ProviderError) as excinfo:
        async for _ in client.stream_chat({"messages": []}):
            pass
    assert excinfo.value.status_code == 502
    assert "daemon unavailable" in excinfo.value.message
    await client._client.aclose()


async def test_ollama_embed_reports_missing_model_as_non_retryable() -> None:
    client = _ollama(lambda request: httpx.Response(404, text="missing"))
    with pytest.raises(ProviderError) as excinfo:
        await client.embed("nomic", ["hello"])
    assert excinfo.value.status_code == 404
    assert excinfo.value.retryable is False
    await client._client.aclose()


async def test_ollama_embed_returns_vectors() -> None:
    client = _ollama(lambda request: httpx.Response(200, json={"embeddings": [[0.1, 0.2]]}))
    data = await client.embed("nomic", ["hello"])
    assert data["embeddings"] == [[0.1, 0.2]]
    await client._client.aclose()


def test_ollama_chat_payload_flattens_content_and_maps_options() -> None:
    client = OllamaClient("http://ollama.test", default_model="llama3.1")
    body = client._chat_payload(
        {
            "messages": [
                {"role": "user", "content": [{"type": "text", "text": "hello"}, {"text": "world"}]},
                {"role": "assistant", "content": "sure", "tool_name": "lookup"},
            ],
            "temperature": 0.2,
            "max_tokens": 64,
            "stop": ["END"],
            "seed": 7,
            "tools": [{"type": "function"}],
            "response_format": {"type": "json_object"},
        },
        stream=False,
    )
    assert body["model"] == "llama3.1"
    assert body["messages"][0]["content"] == "hello\nworld"
    assert body["messages"][1]["tool_name"] == "lookup"
    assert body["options"] == {
        "temperature": 0.2,
        "num_predict": 64,
        "stop": ["END"],
        "seed": 7,
    }
    assert body["tools"] == [{"type": "function"}]
    assert body["format"] == "json"
    assert body["stream"] is False


# -------------------------------------------------------------------- cloud
def test_cloud_enabled_reflects_master_key() -> None:
    assert CloudClient("http://cloud.test/v1", " key ").enabled is True
    assert CloudClient("http://cloud.test/v1", "").enabled is False


def test_cloud_headers_require_a_key() -> None:
    client = CloudClient("http://cloud.test/v1", "")
    with pytest.raises(ProviderError) as excinfo:
        client._headers()
    assert excinfo.value.provider == "cloud"
    assert excinfo.value.retryable is False


async def test_cloud_health_disabled_and_enabled() -> None:
    disabled = CloudClient("http://cloud.test/v1", "")
    assert (await disabled.health())["healthy"] is False

    client = _cloud(lambda request: httpx.Response(200, json={"data": []}))
    assert (await client.health())["healthy"] is True
    await client._client.aclose()


async def test_cloud_health_reports_failure() -> None:
    def handler(request):
        raise httpx.ConnectTimeout("timeout", request=request)

    client = _cloud(handler)
    result = await client.health()
    assert result["healthy"] is False
    assert "unreachable" in result["detail"]
    await client._client.aclose()


async def test_cloud_list_models_disabled_and_error() -> None:
    assert await CloudClient("http://cloud.test/v1", "").list_models() == []

    def handler(request):
        return httpx.Response(500, json={"error": {"message": "kaput"}})

    client = _cloud(handler)
    with pytest.raises(ProviderError) as excinfo:
        await client.list_models()
    assert excinfo.value.status_code == 502
    await client._client.aclose()


async def test_cloud_chat_maps_http_status_and_retryability() -> None:
    client = _cloud(
        lambda request: httpx.Response(
            200,
            json={
                "id": "x",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "hi"}}],
            },
        )
    )
    data = await client.chat({"messages": [{"role": "user", "content": "hi"}]})
    assert data["choices"][0]["message"]["content"] == "hi"
    await client._client.aclose()

    def bad_request(request):
        return httpx.Response(400, json={"error": {"message": "bad input"}})

    invalid = _cloud(bad_request)
    with pytest.raises(ProviderError) as excinfo:
        await invalid.chat({"messages": []})
    assert excinfo.value.status_code == 400
    assert excinfo.value.retryable is False
    assert "bad input" in excinfo.value.message
    await invalid._client.aclose()

    def server_error(request):
        return httpx.Response(503, json={"error": {"message": "down"}})

    failing = _cloud(server_error)
    with pytest.raises(ProviderError) as excinfo:
        await failing.chat({"messages": []})
    assert excinfo.value.status_code == 502
    assert excinfo.value.retryable is True
    await failing._client.aclose()


async def test_cloud_stream_parses_sse_and_skips_keepalives() -> None:
    body = "\n".join(
        [
            "data: " + json.dumps({"choices": [{"delta": {"content": "Cloud"}}]}),
            ": keepalive",
            "data: not-json",
            "data: [DONE]",
            "data: " + json.dumps({"choices": [{"delta": {"content": " reply"}}]}),
        ]
    )
    client = _cloud(lambda request: httpx.Response(200, text=body))
    chunks = [chunk async for chunk in client.stream_chat({"messages": []})]
    assert [chunk["choices"][0]["delta"]["content"] for chunk in chunks] == ["Cloud", " reply"]
    await client._client.aclose()


async def test_cloud_stream_raises_on_error_status() -> None:
    client = _cloud(lambda request: httpx.Response(401, text="unauthorized"))
    with pytest.raises(ProviderError) as excinfo:
        async for _ in client.stream_chat({"messages": []}):
            pass
    assert excinfo.value.status_code == 401
    await client._client.aclose()


async def test_cloud_embed_defaults_the_model() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(200, json={"data": [{"embedding": [0.5]}]})

    client = _cloud(handler)
    result = await client.embed({"input": "hello"})
    assert captured["model"] == "gpt-4o-mini"
    assert result["data"][0]["embedding"] == [0.5]
    await client._client.aclose()


def test_cloud_prepare_strips_non_openai_fields() -> None:
    client = CloudClient("http://cloud.test/v1", "key", default_model="gpt-4o-mini")
    body = client._prepare(
        {
            "messages": [{"role": "user", "content": "hi"}],
            "temperature": 0.1,
            "stream": True,
            "metadata": {"secret": "do-not-forward"},
            "api_key": "sk-aegis-leak",
            "model": "",
        },
        stream=False,
    )
    assert "metadata" not in body
    assert "api_key" not in body
    assert body["model"] == "gpt-4o-mini"
    assert body["stream"] is False
