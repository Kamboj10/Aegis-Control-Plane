"""Live telemetry API (hardware + provider health)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from app.database import utcnow
from app.models import ModelCatalog, TenantKey
from app.schemas.internal import ProviderStatus, TelemetrySnapshot
from app.security import require_role
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_session
from app.config import get_settings

router = APIRouter(prefix="/api/telemetry", tags=["Telemetry"])


def _providers(request: Request) -> list[ProviderStatus]:
    health = getattr(request.app.state, "health", None)
    if health is None:
        return []
    snapshot = health.snapshot()
    return [
        ProviderStatus(
            name=item["name"],
            healthy=bool(item["healthy"]),
            detail=item.get("detail"),
            latency_ms=item.get("latency_ms"),
            enabled=bool(item.get("enabled", True)),
            models=int(item.get("model_count") or 0),
        )
        for item in snapshot.values()
    ]


@router.get("/snapshot", response_model=TelemetrySnapshot)
async def snapshot(
    request: Request,
    actor: TenantKey = Depends(require_role("viewer")),
    session: AsyncSession = Depends(get_session),
) -> TelemetrySnapshot:
    hardware = getattr(request.app.state, "hardware", None)
    latest = hardware.latest() if hardware is not None else None
    if latest is None and hardware is not None:
        latest = await hardware.sample()
    history = hardware.history_payload() if hardware is not None else []

    rows = (
        await session.scalars(
            select(ModelCatalog).where(ModelCatalog.provider == "local", ModelCatalog.is_active.is_(True))
        )
    ).all()
    settings = get_settings()
    return TelemetrySnapshot(
        generated_at=utcnow(),
        hardware=latest or {},
        history=history,
        providers=_providers(request),
        local_models=[row.name for row in rows],
        cloud_enabled=settings.cloud_enabled,
    )


@router.get("/history")
async def history(
    request: Request,
    limit: int = Query(default=60, ge=1, le=1000),
    actor: TenantKey = Depends(require_role("viewer")),
) -> dict[str, object]:
    hardware = getattr(request.app.state, "hardware", None)
    points = hardware.history_payload(limit=limit) if hardware is not None else []
    return {"count": len(points), "points": points}


@router.get("/providers", response_model=list[ProviderStatus])
async def providers(
    request: Request,
    actor: TenantKey = Depends(require_role("viewer")),
) -> list[ProviderStatus]:
    return _providers(request)
