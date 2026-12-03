"""Startup model + administrative knowledge sync engine."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import utcnow
from app.errors import ProviderError
from app.models import KnowledgeEntry, ModelCatalog
from app.registry.knowledge import build_knowledge
from app.schemas.internal import SyncResult

logger = logging.getLogger("aegis.registry")


class ModelRegistrySync:
    def __init__(self, ollama: Any, cloud: Any, health: Any | None = None) -> None:
        self.ollama = ollama
        self.cloud = cloud
        self.health = health
        self._lock = asyncio.Lock()
        self.last_result: SyncResult | None = None

    async def sync(self, session: AsyncSession) -> SyncResult:
        async with self._lock:
            return await self._sync(session)

    async def _sync(self, session: AsyncSession) -> SyncResult:
        cfg = get_settings()
        started_at = utcnow()
        wall_start = time.perf_counter()
        errors: list[str] = []

        local_models: list[dict[str, Any]] = []
        cloud_models: list[dict[str, Any]] = []
        local_ok = False
        cloud_ok = False

        async def fetch_local() -> list[dict[str, Any]]:
            return await self.ollama.list_models()

        async def fetch_cloud() -> list[dict[str, Any]]:
            if not self.cloud.enabled:
                return []
            return await self.cloud.list_models()

        try:
            local_result, cloud_result = await asyncio.wait_for(
                asyncio.gather(fetch_local(), fetch_cloud(), return_exceptions=True),
                timeout=cfg.registry_sync_timeout_seconds,
            )
        except asyncio.TimeoutError:
            errors.append(f"registry sync timed out after {cfg.registry_sync_timeout_seconds}s")
            local_result = ProviderError("local", "timeout")
            cloud_result = ProviderError("cloud", "timeout")

        if isinstance(local_result, BaseException):
            errors.append(f"local: {type(local_result).__name__}: {local_result}")
        else:
            local_models = local_result if isinstance(local_result, list) else []
            local_ok = True

        if isinstance(cloud_result, BaseException):
            errors.append(f"cloud: {type(cloud_result).__name__}: {cloud_result}")
            cloud_ok = False
        else:
            cloud_models = cloud_result if isinstance(cloud_result, list) else []
            cloud_ok = bool(self.cloud.enabled)

        seen_local: set[str] = set()
        for model in local_models:
            name = str(model.get("name") or model.get("model") or "").strip()
            if not name:
                continue
            seen_local.add(name)
            await self._upsert_local(session, name, model)

        seen_cloud: set[str] = set()
        if self.cloud.enabled:
            for model in cloud_models:
                name = str(model.get("id") or model.get("name") or "").strip()
                if not name:
                    continue
                seen_cloud.add(name)
                await self._upsert_cloud(session, name, model)

        deactivated = 0
        if local_ok:
            deactivated += await self._deactivate_missing(session, "local", seen_local)
        if cloud_ok:
            deactivated += await self._deactivate_missing(session, "cloud", seen_cloud)

        knowledge_count = await self._sync_knowledge(session)

        if self.health is not None:
            self.health.local.model_count = len(seen_local)
            self.health.cloud.model_count = len(seen_cloud)

        finished_at = utcnow()
        duration_ms = round((time.perf_counter() - wall_start) * 1000, 2)
        result = SyncResult(
            started_at=started_at,
            finished_at=finished_at,
            duration_ms=duration_ms,
            local_models=len(seen_local),
            cloud_models=len(seen_cloud),
            knowledge_entries=knowledge_count,
            deactivated=deactivated,
            errors=[error[:500] for error in errors],
            cloud_enabled=self.cloud.enabled,
        )
        self.last_result = result
        logger.info(
            "registry sync complete: local=%s cloud=%s knowledge=%s deactivated=%s errors=%s",
            result.local_models,
            result.cloud_models,
            result.knowledge_entries,
            result.deactivated,
            len(result.errors),
        )
        return result

    async def _upsert_local(self, session: AsyncSession, name: str, raw: dict[str, Any]) -> None:
        details = raw.get("details") if isinstance(raw.get("details"), dict) else {}
        row = await session.scalar(
            select(ModelCatalog).where(ModelCatalog.provider == "local", ModelCatalog.name == name)
        )
        now = utcnow()
        capabilities: list[str] = []
        context_length: int | None = None
        family = details.get("family")
        parameter_size = details.get("parameter_size")
        quantization = details.get("quantization_level")
        digest = raw.get("digest")

        needs_show = row is None or row.context_length is None or (digest and row.digest != digest)
        show: dict[str, Any] | None = None
        if needs_show:
            show = await self.ollama.show_model(name, timeout=4.0)

        if isinstance(show, dict):
            show_details = show.get("details") if isinstance(show.get("details"), dict) else {}
            family = family or show_details.get("family")
            parameter_size = parameter_size or show_details.get("parameter_size")
            quantization = quantization or show_details.get("quantization_level")
            model_info = show.get("model_info") if isinstance(show.get("model_info"), dict) else {}
            for key, value in model_info.items():
                if key.endswith(".context_length") and isinstance(value, int):
                    context_length = value
                    break
            raw_capabilities = show.get("capabilities")
            if isinstance(raw_capabilities, list):
                capabilities = [str(item) for item in raw_capabilities]

        if not capabilities:
            capabilities = ["embedding"] if "embed" in name.lower() else ["completion"]

        if row is None:
            row = ModelCatalog(
                provider="local",
                name=name,
                display_name=name,
                family=family,
                parameter_size=parameter_size,
                quantization=quantization,
                context_length=context_length,
                size_bytes=int(raw.get("size") or 0) or None,
                digest=digest,
                capabilities=capabilities,
                raw_metadata={"details": details, "modified_at": raw.get("modified_at")},
                is_active=True,
                last_seen_at=now,
                first_seen_at=now,
            )
            session.add(row)
        else:
            row.display_name = row.display_name or name
            row.family = family or row.family
            row.parameter_size = parameter_size or row.parameter_size
            row.quantization = quantization or row.quantization
            row.context_length = context_length or row.context_length
            row.size_bytes = int(raw.get("size") or 0) or row.size_bytes
            row.digest = digest or row.digest
            row.capabilities = capabilities or row.capabilities
            row.raw_metadata = {"details": details, "modified_at": raw.get("modified_at")}
            row.is_active = True
            row.last_seen_at = now
            session.add(row)

    async def _upsert_cloud(self, session: AsyncSession, name: str, raw: dict[str, Any]) -> None:
        row = await session.scalar(
            select(ModelCatalog).where(ModelCatalog.provider == "cloud", ModelCatalog.name == name)
        )
        now = utcnow()
        capabilities = ["completion", "tools"]
        if "embed" in name.lower():
            capabilities = ["embedding"]
        if row is None:
            row = ModelCatalog(
                provider="cloud",
                name=name,
                display_name=name,
                family=raw.get("owned_by"),
                capabilities=capabilities,
                raw_metadata={"owned_by": raw.get("owned_by"), "created": raw.get("created")},
                is_active=True,
                last_seen_at=now,
                first_seen_at=now,
            )
            session.add(row)
        else:
            row.display_name = row.display_name or name
            row.capabilities = capabilities
            row.raw_metadata = {"owned_by": raw.get("owned_by"), "created": raw.get("created")}
            row.is_active = True
            row.last_seen_at = now
            session.add(row)

    async def _deactivate_missing(self, session: AsyncSession, provider: str, seen: set[str]) -> int:
        rows = (
            await session.scalars(
                select(ModelCatalog).where(ModelCatalog.provider == provider, ModelCatalog.is_active.is_(True))
            )
        ).all()
        count = 0
        for row in rows:
            if row.name not in seen:
                row.is_active = False
                session.add(row)
                count += 1
        return count

    async def _sync_knowledge(self, session: AsyncSession) -> int:
        cfg = get_settings()
        entries = build_knowledge(cfg)
        for entry in entries:
            existing = await session.scalar(
                select(KnowledgeEntry).where(
                    KnowledgeEntry.category == entry["category"], KnowledgeEntry.key == entry["key"]
                )
            )
            if existing is None:
                session.add(
                    KnowledgeEntry(
                        category=entry["category"],
                        key=entry["key"],
                        title=entry["title"],
                        content=entry["content"],
                        source=entry["source"],
                        checksum=entry["checksum"],
                        version=cfg.app_version,
                    )
                )
            elif existing.checksum != entry["checksum"]:
                existing.title = entry["title"]
                existing.content = entry["content"]
                existing.source = entry["source"]
                existing.checksum = entry["checksum"]
                existing.version = cfg.app_version
                session.add(existing)
        await session.flush()
        return len(entries)

    async def health_check(self) -> dict[str, Any]:
        result: dict[str, Any] = {"local": False, "cloud": False}
        try:
            local = await self.ollama.health()
            result["local"] = bool(local.get("healthy"))
        except Exception:  # pragma: no cover - defensive
            result["local"] = False
        if self.cloud.enabled:
            try:
                cloud = await self.cloud.health()
                result["cloud"] = bool(cloud.get("healthy"))
            except Exception:  # pragma: no cover - defensive
                result["cloud"] = False
        return result


def knowledge_as_prompt(entries: list[KnowledgeEntry]) -> str:
    blocks = []
    for entry in entries:
        blocks.append(f"### {entry.category}/{entry.key}: {entry.title}\n{entry.content}")
    return "\n\n".join(blocks)


def last_sync_age_seconds(result: SyncResult | None, now: datetime | None = None) -> float | None:
    if result is None:
        return None
    current = now or utcnow()
    return max(0.0, (current - result.finished_at).total_seconds())
