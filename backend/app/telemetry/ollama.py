"""Async Ollama client with OpenAI-normalized helpers."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.errors import ProviderError


class OllamaClient:
    def __init__(self, base_url: str, timeout_seconds: float = 180.0, default_model: str = "gemma3:1b") -> None:
        self.base_url = base_url.rstrip("/")
        self.default_model = default_model
        self.timeout_seconds = timeout_seconds
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(connect=5.0, read=timeout_seconds, write=30.0, pool=5.0),
            headers={"User-Agent": "Aegis-CP/1.0 (ollama)"},
        )

    async def close(self) -> None:
        await self._client.aclose()

    # ----------------------------------------------------------------- health
    async def health(self, timeout: float = 3.0) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            response = await self._client.get("/api/version", timeout=timeout)
            response.raise_for_status()
            version = response.json().get("version", "unknown")
            latency = round((time.perf_counter() - started) * 1000, 2)
            return {"healthy": True, "version": version, "latency_ms": latency, "detail": f"Ollama {version}"}
        except (httpx.HTTPError, ValueError) as exc:
            return {
                "healthy": False,
                "version": None,
                "latency_ms": round((time.perf_counter() - started) * 1000, 2),
                "detail": f"unreachable: {type(exc).__name__}",
            }

    # ----------------------------------------------------------------- models
    async def list_models(self, timeout: float | None = None) -> list[dict[str, Any]]:
        try:
            response = await self._client.get("/api/tags", timeout=timeout or 10.0)
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError("local", f"failed to list Ollama models: {exc}", status_code=503) from exc
        models = payload.get("models", [])
        return models if isinstance(models, list) else []

    async def show_model(self, name: str, timeout: float = 5.0) -> dict[str, Any] | None:
        try:
            response = await self._client.post("/api/show", json={"name": name}, timeout=timeout)
            response.raise_for_status()
            data = response.json()
            return data if isinstance(data, dict) else None
        except (httpx.HTTPError, ValueError):
            return None

    async def pull_model(self, name: str) -> None:  # pragma: no cover - operational action
        async with self._client.stream("POST", "/api/pull", json={"name": name, "stream": False}) as response:
            response.raise_for_status()

    # ------------------------------------------------------------------- chat
    def _chat_payload(self, payload: dict[str, Any], stream: bool) -> dict[str, Any]:
        messages: list[dict[str, Any]] = []
        for message in payload.get("messages", []):
            content = message.get("content")
            if isinstance(content, list):
                text = "\n".join(
                    part.get("text", "") for part in content if isinstance(part, dict) and isinstance(part.get("text"), str)
                )
            else:
                text = content or ""
            entry: dict[str, Any] = {"role": message.get("role", "user"), "content": text}
            if message.get("tool_calls"):
                entry["tool_calls"] = message["tool_calls"]
            if message.get("tool_name"):
                entry["tool_name"] = message["tool_name"]
            messages.append(entry)

        options: dict[str, Any] = {}
        mappings = {
            "temperature": "temperature",
            "top_p": "top_p",
            "max_tokens": "num_predict",
            "max_completion_tokens": "num_predict",
            "stop": "stop",
            "seed": "seed",
            "presence_penalty": "presence_penalty",
            "frequency_penalty": "frequency_penalty",
        }
        for source, target in mappings.items():
            value = payload.get(source)
            if value is not None:
                options[target] = value

        body: dict[str, Any] = {
            "model": payload.get("model") or self.default_model,
            "messages": messages,
            "stream": stream,
        }
        if options:
            body["options"] = options
        if payload.get("tools"):
            body["tools"] = payload["tools"]
        if payload.get("response_format", {}).get("type") == "json_object" if isinstance(payload.get("response_format"), dict) else False:
            body["format"] = "json"
        return body

    async def chat(self, payload: dict[str, Any]) -> dict[str, Any]:
        body = self._chat_payload(payload, stream=False)
        try:
            response = await self._client.post("/api/chat", json=body)
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPStatusError as exc:
            detail = _safe_detail(exc.response)
            raise ProviderError("local", f"Ollama returned {exc.response.status_code}: {detail}", status_code=502) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError("local", f"Ollama request failed: {type(exc).__name__}", status_code=503) from exc
        if not isinstance(data, dict):
            raise ProviderError("local", "Ollama returned an unexpected payload", status_code=502)
        return data

    async def stream_chat(self, payload: dict[str, Any]) -> AsyncIterator[dict[str, Any]]:
        body = self._chat_payload(payload, stream=True)
        try:
            async with self._client.stream("POST", "/api/chat", json=body) as response:
                if response.status_code >= 400:
                    raw = await response.aread()
                    raise ProviderError(
                        "local",
                        f"Ollama returned {response.status_code}: {raw.decode('utf-8', errors='ignore')[:300]}",
                        status_code=502,
                    )
                async for line in response.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        chunk = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(chunk, dict):
                        yield chunk
        except httpx.HTTPError as exc:
            raise ProviderError("local", f"Ollama stream failed: {type(exc).__name__}", status_code=503) from exc

    # -------------------------------------------------------------- embeddings
    async def embed(self, model: str, inputs: list[str]) -> dict[str, Any]:
        try:
            response = await self._client.post("/api/embed", json={"model": model, "input": inputs})
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                raise ProviderError("local", f"embedding model '{model}' is not installed", status_code=404, retryable=False) from exc
            raise ProviderError("local", f"Ollama embedding failed: {exc.response.status_code}", status_code=502) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError("local", f"Ollama embedding request failed: {type(exc).__name__}", status_code=503) from exc
        if not isinstance(data, dict):
            raise ProviderError("local", "Ollama returned an unexpected embedding payload", status_code=502)
        return data


def _safe_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
        if isinstance(payload, dict):
            return str(payload.get("error") or payload)[:300]
        return str(payload)[:300]
    except ValueError:
        return response.text[:300]

