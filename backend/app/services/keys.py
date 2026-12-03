"""Tenant-key lifecycle service."""

from __future__ import annotations

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import utcnow
from app.models import TenantKey
from app.security.auth import generate_api_key, hash_api_key, key_display_prefix


class KeyServiceError(Exception):
    pass


def _apply_defaults(
    *,
    rpm_limit: int | None,
    daily_budget_usd: float | None,
) -> tuple[int, float]:
    cfg = get_settings()
    return (
        rpm_limit if rpm_limit is not None else cfg.default_rpm_limit,
        daily_budget_usd if daily_budget_usd is not None else cfg.default_daily_budget_usd,
    )


async def create_tenant_key(
    session: AsyncSession,
    *,
    name: str,
    role: str = "operator",
    rpm_limit: int | None = None,
    daily_budget_usd: float | None = None,
    notes: str | None = None,
    raw_key: str | None = None,
) -> tuple[TenantKey, str]:
    cfg = get_settings()
    clean_name = name.strip()
    if not clean_name:
        raise KeyServiceError("name is required")
    if role not in {"admin", "operator", "auditor", "viewer"}:
        raise KeyServiceError(f"invalid role '{role}'")
    duplicate = await session.scalar(select(TenantKey).where(TenantKey.name == clean_name))
    if duplicate is not None:
        raise KeyServiceError(f"a tenant named '{clean_name}' already exists")

    rpm, budget = _apply_defaults(rpm_limit=rpm_limit, daily_budget_usd=daily_budget_usd)
    secret = raw_key or generate_api_key()
    tenant = TenantKey(
        name=clean_name,
        key_prefix=key_display_prefix(secret),
        key_hash=hash_api_key(secret),
        role=role,
        is_active=True,
        rpm_limit=rpm,
        daily_budget_usd=budget,
        notes=notes,
        spend_reset_at=utcnow(),
    )
    session.add(tenant)
    await session.flush()
    return tenant, secret


async def rotate_tenant_key(session: AsyncSession, tenant: TenantKey, raw_key: str | None = None) -> tuple[TenantKey, str]:
    secret = raw_key or generate_api_key()
    tenant.key_hash = hash_api_key(secret)
    tenant.key_prefix = key_display_prefix(secret)
    tenant.last_used_at = None
    session.add(tenant)
    await session.flush()
    return tenant, secret


async def revoke_tenant_key(session: AsyncSession, tenant: TenantKey, *, actor: str) -> TenantKey:
    if tenant.revoked_at is not None:
        return tenant
    tenant.is_active = False
    tenant.revoked_at = utcnow()
    tenant.notes = (tenant.notes or "") + f"\nRevoked by {actor} at {utcnow().isoformat()}Z"
    session.add(tenant)
    await session.flush()
    return tenant


async def get_tenant(session: AsyncSession, tenant_id: str) -> TenantKey | None:
    return await session.get(TenantKey, tenant_id)


async def list_tenants(session: AsyncSession, *, include_revoked: bool = True) -> list[TenantKey]:
    statement = select(TenantKey).order_by(desc(TenantKey.created_at))
    if not include_revoked:
        statement = statement.where(TenantKey.revoked_at.is_(None))
    result = await session.scalars(statement)
    return list(result)


async def find_tenant_by_name(session: AsyncSession, name: str) -> TenantKey | None:
    return await session.scalar(select(TenantKey).where(TenantKey.name == name))
