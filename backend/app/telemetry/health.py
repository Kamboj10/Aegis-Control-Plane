"""Provider health tracking with a short TTL cache."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

from app.config import get_settings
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
        local_result, cloud_result = await asyncio.gather(
            ollama.health(timeout=cfg.provider_health_timeout_seconds),
            cloud.health(timeout=cfg.provider_health_timeout_seconds),
            return_exceptions=True,
        )
        now = time.monotonic()

        if isinstance(local_result, BaseException):
            self.local = ProviderState("local", True, False, f"error: {type(local_result).__name__}", None, now)
        else:
            self.local = ProviderState(
                name="local",
                enabled=True,
                healthy=bool(local_result.get("healthy")),
                detail=str(local_result.get("detail") or ""),
                latency_ms=local_result.get("latency_ms"),
                checked_at=now,
            )

        if isinstance(cloud_result, BaseException):
            self.cloud = ProviderState("cloud", cloud.enabled, False, f"error: {type(cloud_result).__name__}", None, now)
        else:
            self.cloud = ProviderState(
                name="cloud",
                enabled=cloud.enabled,
                healthy=bool(cloud_result.get("healthy")),
                detail=str(cloud_result.get("detail") or ""),
                latency_ms=cloud_result.get("latency_ms"),
                checked_at=now,
            )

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
