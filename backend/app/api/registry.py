"""Model registry and administrative-knowledge API."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_session
from app.models import KnowledgeEntry, ModelCatalog, TenantKey
from app.registry.sync import last_sync_age_seconds
from app.schemas.internal import KnowledgeOut, ModelOut, SyncResult
from app.security import require_operator, require_role
from app.services import write_audit

router = APIRouter(prefix="/api/registry", tags=["Model Registry"])


@router.get("/models", response_model=list[ModelOut])
async def list_models(
    provider: str | None = None,
    include_inactive: bool = False,
    actor: TenantKey = Depends(require_role("viewer")),
    session: AsyncSession = Depends(get_session),
) -> list[ModelOut]:
    statement = select(ModelCatalog).order_by(ModelCatalog.provider, ModelCatalog.name)
    if provider:
        statement = statement.where(ModelCatalog.provider == provider)
    if not include_inactive:
        statement = statement.where(ModelCatalog.is_active.is_(True))
    rows = (await session.scalars(statement)).all()
    return [ModelOut.model_validate(row) for row in rows]


@router.get("/knowledge", response_model=list[KnowledgeOut])
async def list_knowledge(
    category: str | None = None,
    actor: TenantKey = Depends(require_role("viewer")),
    session: AsyncSession = Depends(get_session),
) -> list[KnowledgeOut]:
    statement = select(KnowledgeEntry).order_by(KnowledgeEntry.category, KnowledgeEntry.key)
    if category:
        statement = statement.where(KnowledgeEntry.category == category)
    rows = (await session.scalars(statement)).all()
    return [KnowledgeOut.model_validate(row) for row in rows]


@router.get("/status")
async def registry_status(
    request: Request,
    actor: TenantKey = Depends(require_role("viewer")),
    session: AsyncSession = Depends(get_session),
) -> dict[str, object]:
    from app.config import get_settings

    settings = get_settings()
    local = int(
        await session.scalar(
            select(func.count(ModelCatalog.id)).where(
                ModelCatalog.provider == "local", ModelCatalog.is_active.is_(True)
            )
        )
        or 0
    )
    cloud = int(
        await session.scalar(
            select(func.count(ModelCatalog.id)).where(
                ModelCatalog.provider == "cloud", ModelCatalog.is_active.is_(True)
            )
        )
        or 0
    )
    knowledge = int(await session.scalar(select(func.count(KnowledgeEntry.id))) or 0)
    engine = getattr(request.app.state, "registry_sync", None)
    return {
        "local_models": local,
        "cloud_models": cloud,
        "knowledge_entries": knowledge,
        "sync_interval_minutes": settings.registry_sync_interval_minutes,
        "sync_on_startup": settings.registry_sync_on_startup,
        "last_sync_age_seconds": last_sync_age_seconds(engine.last_result) if engine else None,
    }


@router.post("/sync", response_model=SyncResult)
async def trigger_sync(
    request: Request,
    actor: TenantKey = Depends(require_operator),
    session: AsyncSession = Depends(get_session),
) -> SyncResult:
    engine = getattr(request.app.state, "registry_sync", None)
    if engine is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="registry sync engine unavailable")
    result = await engine.sync(session)
    await write_audit(
        session,
        action="registry.sync",
        tenant_key_id=actor.id,
        tenant_name=actor.name,
        status="success" if not result.errors else "partial",
        request=request,
        detail={
            "local_models": result.local_models,
            "cloud_models": result.cloud_models,
            "knowledge_entries": result.knowledge_entries,
            "deactivated": result.deactivated,
            "errors": result.errors[:5],
        },
    )
    await session.commit()
    return result


@router.get("/sync/status")
async def sync_status(
    request: Request,
    actor: TenantKey = Depends(require_role("viewer")),
) -> dict[str, object]:
    engine = getattr(request.app.state, "registry_sync", None)
    if engine is None:
        return {"available": False, "last_result": None, "age_seconds": None}
    return {
        "available": True,
        "last_result": engine.last_result.model_dump(mode="json") if engine.last_result else None,
        "age_seconds": last_sync_age_seconds(engine.last_result),
    }
