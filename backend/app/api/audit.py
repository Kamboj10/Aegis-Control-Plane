"""Audit-ledger read API with server-side filtering and pagination."""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_session, utcnow
from app.models import AuditLog, TenantKey
from app.schemas.internal import AuditOut, AuditPage
from app.security import require_auditor

router = APIRouter(prefix="/api/audit", tags=["Audit Ledger"])


@router.get("", response_model=AuditPage)
async def list_audit(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    action: str | None = Query(default=None, max_length=64),
    status_filter: str | None = Query(default=None, alias="status", max_length=24),
    tenant: str | None = Query(default=None, max_length=120),
    hours: int | None = Query(default=None, ge=1, le=24 * 90),
    search: str | None = Query(default=None, max_length=120),
    actor: TenantKey = Depends(require_auditor),
    session: AsyncSession = Depends(get_session),
) -> AuditPage:
    filters = []
    if action:
        filters.append(AuditLog.action == action)
    if status_filter:
        filters.append(AuditLog.status == status_filter)
    if tenant:
        filters.append(AuditLog.tenant_name == tenant)
    if hours:
        filters.append(AuditLog.created_at >= utcnow() - timedelta(hours=hours))
    if search:
        like = f"%{search}%"
        filters.append(
            (AuditLog.model.ilike(like))
            | (AuditLog.resource.ilike(like))
            | (AuditLog.request_id.ilike(like))
            | (AuditLog.tenant_name.ilike(like))
        )

    count_statement = select(func.count(AuditLog.id))
    rows_statement = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit).offset(offset)
    for condition in filters:
        count_statement = count_statement.where(condition)
        rows_statement = rows_statement.where(condition)

    total = int(await session.scalar(count_statement) or 0)
    rows = (await session.scalars(rows_statement)).all()
    return AuditPage(
        items=[AuditOut.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/facets")
async def audit_facets(
    actor: TenantKey = Depends(require_auditor),
    session: AsyncSession = Depends(get_session),
) -> dict[str, object]:
    actions = (
        await session.execute(select(AuditLog.action, func.count(AuditLog.id)).group_by(AuditLog.action))
    ).all()
    statuses = (
        await session.execute(select(AuditLog.status, func.count(AuditLog.id)).group_by(AuditLog.status))
    ).all()
    tenants = (
        await session.execute(
            select(AuditLog.tenant_name, func.count(AuditLog.id))
            .where(AuditLog.tenant_name.is_not(None))
            .group_by(AuditLog.tenant_name)
        )
    ).all()
    since: datetime = utcnow() - timedelta(hours=24)
    recent = int(
        await session.scalar(select(func.count(AuditLog.id)).where(AuditLog.created_at >= since)) or 0
    )
    return {
        "actions": [{"value": row[0], "count": row[1]} for row in actions],
        "statuses": [{"value": row[0], "count": row[1]} for row in statuses],
        "tenants": [{"value": row[0], "count": row[1]} for row in tenants],
        "last_24h": recent,
    }
