"""Provider health tracking with a short TTL cache."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Iterable

from app.config import get_settings
from app.router.hybrid import DEFAULT_LOCAL_MODEL, resolve_local_model
from app.telemetry.cloud import CloudClient
from app.telemetry.ollama import OllamaClient


@dataclass
class ProviderState:
    name: str
    enabled: bool = True
    healthy: bool = False
    detail: str = "not checked"
    latency_ms: float | None = None
    checked_at: float = 0.0
    model_count: int = 0
    local_models: tuple[str, ...] = ()
    resolved_default_model: str | None = None


async def _list_local_model_names(ollama: OllamaClient, timeout: float) -> list[str]:
    try:
        models = await ollama.list_models(timeout=timeout)
    except Exception:
        return []
    names: list[str] = []
    for model in models:
        if not isinstance(model, dict):
            continue
        name = model.get("name") or model.get("model")
        if isinstance(name, str) and name.strip():
            names.append(name.strip())
    return sorted(set(names))


async def _count_local_models(ollama: OllamaClient, timeout: float) -> int:
    return len(await _list_local_model_names(ollama, timeout))


async def _count_cloud_models(cloud: CloudClient, timeout: float) -> int:
    if not cloud.enabled:
        return 0
    try:
        return len(await cloud.list_models(timeout=timeout))
    except Exception:
        return 0


@dataclass
class ProviderHealthMonitor:
    ttl_seconds: float = 15.0
    local: ProviderState = field(default_factory=lambda: ProviderState("local"))
    cloud: ProviderState = field(default_factory=lambda: ProviderState("cloud", enabled=False))
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def ensure_fresh(
        self,
        ollama: OllamaClient,
        cloud: CloudClient,
        *,
        force: bool = False,
    ) -> None:
        now = time.monotonic()
        oldest = min(self.local.checked_at or 0.0, self.cloud.checked_at or 0.0)
        if not force and self.local.checked_at and now - oldest < self.ttl_seconds:
            return
        async with self._lock:
            now = time.monotonic()
            oldest = min(self.local.checked_at or 0.0, self.cloud.checked_at or 0.0)
            if not force and self.local.checked_at and now - oldest < self.ttl_seconds:
                return
            await self._refresh(ollama, cloud)

    async def refresh(self, ollama: OllamaClient, cloud: CloudClient) -> None:
        async with self._lock:
            await self._refresh(ollama, cloud)

    async def _refresh(self, ollama: OllamaClient, cloud: CloudClient) -> None:
        cfg = get_settings()
        timeout = cfg.provider_health_timeout_seconds
        local_result, cloud_result = await asyncio.gather(
            ollama.health(timeout=timeout),
            cloud.health(timeout=timeout),
            return_exceptions=True,
        )
        local_names, cloud_count = await asyncio.gather(
            _list_local_model_names(ollama, timeout),
            _count_cloud_models(cloud, timeout),
        )
        local_names = sorted(set(local_names))
        now = time.monotonic()
        resolved_local = self.resolve_local_default(
            cfg.ollama_default_model,
            catalog_models=local_names,
        )

        if isinstance(local_result, BaseException):
            self.local = ProviderState(
                "local",
                True,
                False,
                f"error: {type(local_result).__name__}",
                None,
                now,
                len(local_names),
                tuple(local_names),
                resolved_local,
            )
        else:
            self.local = ProviderState(
                name="local",
                enabled=True,
                healthy=bool(local_result.get("healthy")),
                detail=str(local_result.get("detail") or ""),
                latency_ms=local_result.get("latency_ms"),
                checked_at=now,
                model_count=len(local_names),
                local_models=tuple(local_names),
                resolved_default_model=resolved_local,
            )

        if isinstance(cloud_result, BaseException):
            self.cloud = ProviderState(
                "cloud", cloud.enabled, False, f"error: {type(cloud_result).__name__}", None, now, cloud_count
            )
        else:
            self.cloud = ProviderState(
                name="cloud",
                enabled=cloud.enabled,
                healthy=bool(cloud_result.get("healthy")),
                detail=str(cloud_result.get("detail") or ""),
                latency_ms=cloud_result.get("latency_ms"),
                checked_at=now,
                model_count=cloud_count,
            )

    def resolve_local_default(
        self,
        configured_default: str | None = None,
        *,
        catalog_models: Iterable[str] | None = None,
    ) -> str:
        """Resolve a configured local model against active local catalog names.

        ``catalog_models`` should contain active ``model_catalog`` rows with
        provider='local'. If omitted, models discovered from Ollama are used.
        """
        configured = configured_default or DEFAULT_LOCAL_MODEL
        models = list(catalog_models) if catalog_models is not None else list(self.local.local_models)
        return resolve_local_model(configured, models, configured)

    # Friendly aliases for callers/UI.
    def resolved_local_default_model(
        self,
        configured_default: str | None = None,
        *,
        catalog_models: Iterable[str] | None = None,
    ) -> str:
        return self.resolve_local_default(configured_default, catalog_models=catalog_models)

    @property
    def local_default_model(self) -> str:
        return self.local.resolved_default_model or self.resolve_local_default(DEFAULT_LOCAL_MODEL)

    @property
    def local_healthy(self) -> bool:
        return self.local.healthy

    @property
    def cloud_healthy(self) -> bool:
        return self.cloud.enabled and self.cloud.healthy

    def snapshot(self) -> dict[str, Any]:
        return {
            "local": {
                "name": "local",
                "enabled": True,
                "healthy": self.local.healthy,
                "detail": self.local.detail,
                "latency_ms": self.local.latency_ms,
                "model_count": self.local.model_count,
                "local_models": list(self.local.local_models),
                "resolved_default_model": self.local.resolved_default_model or self.local_default_model,
            },
            "cloud": {
                "name": "cloud",
                "enabled": self.cloud.enabled,
                "healthy": self.cloud.healthy,
                "detail": self.cloud.detail,
                "latency_ms": self.cloud.latency_ms,
                "model_count": self.cloud.model_count,
            },
        }
