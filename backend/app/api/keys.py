"""Tenant API-key administration."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_session, utcnow
from app.models import TenantKey
from app.schemas.internal import (
    MessageResponse,
    TenantKeyCreate,
    TenantKeyCreated,
    TenantKeyOut,
    TenantKeyUpdate,
)
from app.security import get_current_key, require_admin, require_auditor
from app.services import (
    KeyServiceError,
    create_tenant_key,
    revoke_tenant_key,
    rotate_tenant_key,
    write_audit,
)

router = APIRouter(prefix="/api/keys", tags=["Tenant Keys"])


async def _get_or_404(session: AsyncSession, key_id: str) -> TenantKey:
    tenant = await session.get(TenantKey, key_id)
    if tenant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"tenant '{key_id}' not found")
    return tenant


def _as_out(tenant: TenantKey) -> TenantKeyOut:
    out = TenantKeyOut.model_validate(tenant)
    out.budget_remaining = tenant.budget_remaining
    return out


@router.get("", response_model=list[TenantKeyOut])
async def list_keys(
    include_revoked: bool = True,
    actor: TenantKey = Depends(require_auditor),
    session: AsyncSession = Depends(get_session),
) -> list[TenantKeyOut]:
    statement = select(TenantKey).order_by(desc(TenantKey.created_at))
    if not include_revoked:
        statement = statement.where(TenantKey.revoked_at.is_(None))
    rows = (await session.scalars(statement)).all()
    return [_as_out(row) for row in rows]


@router.post("", response_model=TenantKeyCreated, status_code=status.HTTP_201_CREATED)
async def create_key(
    payload: TenantKeyCreate,
    request: Request,
    actor: TenantKey = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> TenantKeyCreated:
    try:
        tenant, secret = await create_tenant_key(
            session,
            name=payload.name,
            role=payload.role,
            rpm_limit=payload.rpm_limit,
            daily_budget_usd=payload.daily_budget_usd,
            notes=payload.notes,
        )
    except KeyServiceError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    await write_audit(
        session,
        action="keys.created",
        tenant_key_id=actor.id,
        tenant_name=actor.name,
        resource=tenant.id,
        request=request,
        detail={"name": tenant.name, "role": tenant.role, "rpm_limit": tenant.rpm_limit, "budget": tenant.daily_budget_usd},
    )
    await session.commit()
    created = _as_out(tenant)
    return TenantKeyCreated(**created.model_dump(), api_key=secret)


@router.get("/{key_id}", response_model=TenantKeyOut)
async def get_key(
    key_id: str,
    actor: TenantKey = Depends(require_auditor),
    session: AsyncSession = Depends(get_session),
) -> TenantKeyOut:
    return _as_out(await _get_or_404(session, key_id))


@router.patch("/{key_id}", response_model=TenantKeyOut)
async def update_key(
    key_id: str,
    payload: TenantKeyUpdate,
    request: Request,
    actor: TenantKey = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> TenantKeyOut:
    tenant = await _get_or_404(session, key_id)
    if tenant.id == actor.id and payload.is_active is False:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot deactivate your own key.")
    if tenant.id == actor.id and payload.role is not None and payload.role != "admin":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot demote your own admin key.")

    changes: dict[str, object] = {}
    for field in ("name", "role", "rpm_limit", "daily_budget_usd", "notes"):
        value = getattr(payload, field)
        if value is not None:
            setattr(tenant, field, value)
            changes[field] = value
    if payload.is_active is not None:
        tenant.is_active = payload.is_active
        tenant.revoked_at = None if payload.is_active else (tenant.revoked_at or utcnow())
        changes["is_active"] = payload.is_active
    session.add(tenant)
    await session.flush()
    await write_audit(
        session,
        action="keys.updated",
        tenant_key_id=actor.id,
        tenant_name=actor.name,
        resource=tenant.id,
        request=request,
        detail={"target": tenant.name, "changes": changes},
    )
    await session.commit()
    return _as_out(tenant)


@router.post("/{key_id}/rotate", response_model=TenantKeyCreated)
async def rotate_key(
    key_id: str,
    request: Request,
    actor: TenantKey = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> TenantKeyCreated:
    tenant = await _get_or_404(session, key_id)
    _, secret = await rotate_tenant_key(session, tenant)
    tenant.is_active = True
    tenant.revoked_at = None
    session.add(tenant)
    await write_audit(
        session,
        action="keys.rotated",
        tenant_key_id=actor.id,
        tenant_name=actor.name,
        resource=tenant.id,
        request=request,
        detail={"target": tenant.name},
    )
    await session.commit()
    rotated = _as_out(tenant)
    return TenantKeyCreated(**rotated.model_dump(), api_key=secret)


@router.delete("/{key_id}", response_model=MessageResponse)
async def revoke_key(
    key_id: str,
    request: Request,
    actor: TenantKey = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> MessageResponse:
    tenant = await _get_or_404(session, key_id)
    if tenant.id == actor.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot revoke your own key.")
    await revoke_tenant_key(session, tenant, actor=actor.name)
    await write_audit(
        session,
        action="keys.revoked",
        tenant_key_id=actor.id,
        tenant_name=actor.name,
        resource=tenant.id,
        status="success",
        request=request,
        detail={"target": tenant.name},
    )
    await session.commit()
    return MessageResponse(ok=True, message=f"Key '{tenant.name}' revoked.")
