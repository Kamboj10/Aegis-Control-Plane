"""OpenAI-compatible cloud provider client (server-side master key only)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.errors import ProviderError


class CloudClient:
    """Talks to any OpenAI-compatible API.

    The master ``CLOUD_API_KEY`` lives only in this process.  Client
    applications authenticate to Aegis with their own ``sk-aegis-`` key and
    never receive cloud credentials.
    """

    def __init__(self, base_url: str, api_key: str, timeout_seconds: float = 180.0, default_model: str = "gpt-4o-mini") -> None:
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key.strip()
        self.default_model = default_model
        self.timeout_seconds = timeout_seconds
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(connect=10.0, read=timeout_seconds, write=60.0, pool=10.0),
            headers={"User-Agent": "Aegis-CP/1.0 (cloud-proxy)"},
        )

    @property
    def enabled(self) -> bool:
        return bool(self._api_key)

    async def close(self) -> None:
        await self._client.aclose()

    def _headers(self) -> dict[str, str]:
        if not self.enabled:
            raise ProviderError("cloud", "CLOUD_API_KEY is not configured", status_code=503, retryable=False)
        return {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}

    async def health(self, timeout: float = 4.0) -> dict[str, Any]:
        if not self.enabled:
            return {"healthy": False, "detail": "cloud disabled (no master key)", "latency_ms": None}
        try:
            response = await self._client.get("/models", headers=self._headers(), timeout=timeout)
            response.raise_for_status()
            return {"healthy": True, "detail": "reachable", "latency_ms": None}
        except ProviderError as exc:
            return {"healthy": False, "detail": exc.message, "latency_ms": None}
        except (httpx.HTTPError, ValueError) as exc:
            return {"healthy": False, "detail": f"unreachable: {type(exc).__name__}", "latency_ms": None}

    async def list_models(self, timeout: float | None = None) -> list[dict[str, Any]]:
        if not self.enabled:
            return []
        try:
            response = await self._client.get("/models", headers=self._headers(), timeout=timeout or 15.0)
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPStatusError as exc:
            raise ProviderError("cloud", f"cloud /models returned {exc.response.status_code}", status_code=502) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError("cloud", f"cloud /models failed: {type(exc).__name__}", status_code=503) from exc
        data = payload.get("data", []) if isinstance(payload, dict) else []
        return data if isinstance(data, list) else []

    async def chat(self, payload: dict[str, Any]) -> dict[str, Any]:
        body = self._prepare(payload, stream=False)
        try:
            response = await self._client.post("/chat/completions", json=body, headers=self._headers())
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPStatusError as exc:
            detail = _safe_detail(exc.response)
            status = exc.response.status_code
            retryable = status >= 500 or status == 429
            raise ProviderError("cloud", f"cloud returned {status}: {detail}", status_code=502 if status >= 500 else status, retryable=retryable) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError("cloud", f"cloud request failed: {type(exc).__name__}", status_code=503) from exc
        if not isinstance(data, dict):
            raise ProviderError("cloud", "cloud returned an unexpected payload", status_code=502)
        return data

    async def stream_chat(self, payload: dict[str, Any]) -> AsyncIterator[dict[str, Any]]:
        body = self._prepare(payload, stream=True)
        try:
            async with self._client.stream("POST", "/chat/completions", json=body, headers=self._headers()) as response:
                if response.status_code >= 400:
                    raw = await response.aread()
                    raise ProviderError(
                        "cloud",
                        f"cloud returned {response.status_code}: {raw.decode('utf-8', errors='ignore')[:300]}",
                        status_code=502 if response.status_code >= 500 else response.status_code,
                    )
                async for line in response.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if not data or data == "[DONE]":
                        continue
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(chunk, dict):
                        yield chunk
        except httpx.HTTPError as exc:
            raise ProviderError("cloud", f"cloud stream failed: {type(exc).__name__}", status_code=503) from exc

    async def embed(self, payload: dict[str, Any]) -> dict[str, Any]:
        body = dict(payload)
        if not body.get("model"):
            body["model"] = self.default_model
        try:
            response = await self._client.post("/embeddings", json=body, headers=self._headers())
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPStatusError as exc:
            raise ProviderError("cloud", f"cloud embeddings returned {exc.response.status_code}", status_code=502) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError("cloud", f"cloud embeddings failed: {type(exc).__name__}", status_code=503) from exc
        if not isinstance(data, dict):
            raise ProviderError("cloud", "cloud returned an unexpected embedding payload", status_code=502)
        return data

    def _prepare(self, payload: dict[str, Any], *, stream: bool) -> dict[str, Any]:
        # Strip Aegis-internal fields; never forward client credentials.
        allowed = {
            "model",
            "messages",
            "temperature",
            "top_p",
            "n",
            "stop",
            "max_tokens",
            "max_completion_tokens",
            "presence_penalty",
            "frequency_penalty",
            "seed",
            "user",
            "tools",
            "tool_choice",
            "response_format",
            "logprobs",
            "top_logprobs",
        }
        body = {key: value for key, value in payload.items() if key in allowed and value is not None}
        body["model"] = body.get("model") or self.default_model
        body["stream"] = stream
        return body


def _safe_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, dict):
                return str(error.get("message", error))[:300]
            return str(error or payload)[:300]
        return str(payload)[:300]
    except ValueError:
        return response.text[:300]
