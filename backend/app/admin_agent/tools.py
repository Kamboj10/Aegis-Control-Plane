"""Structured administrative tools exposed to the copilot and HITL executor."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Literal

from pydantic import BaseModel, Field, ValidationError, model_validator
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import utcnow
from app.models import ApprovalTicket, AuditLog, ModelCatalog, RoutingPolicy, TenantKey
from app.security.vault import encrypt_secret
from app.services.keys import (
    KeyServiceError,
    create_tenant_key,
    revoke_tenant_key,
    rotate_tenant_key,
)


class ToolArgumentError(Exception):
    pass


# ------------------------------------------------------------------ arguments
class EmptyArgs(BaseModel):
    model_config = {"extra": "forbid"}


class ListModelsArgs(BaseModel):
    model_config = {"extra": "forbid"}
    provider: Literal["local", "cloud"] | None = None


class QueryAuditArgs(BaseModel):
    model_config = {"extra": "forbid"}
    limit: int = Field(default=10, ge=1, le=100)
    action: str | None = Field(default=None, max_length=64)
    status: str | None = Field(default=None, max_length=24)


class ReferenceArgs(BaseModel):
    model_config = {"extra": "forbid"}
    name: str | None = Field(default=None, max_length=120)
    tenant_id: str | None = Field(default=None, max_length=36)

    @model_validator(mode="after")
    def _require_reference(self):
        if not self.name and not self.tenant_id:
            raise ValueError("provide either 'name' or 'tenant_id'")
        return self


class CreateTenantArgs(BaseModel):
    model_config = {"extra": "forbid"}
    name: str = Field(min_length=2, max_length=120)
    role: Literal["admin", "operator", "auditor", "viewer"] = "operator"
    rpm_limit: int | None = Field(default=None, ge=1, le=100_000)
    daily_budget_usd: float | None = Field(default=None, ge=0, le=1_000_000)
    notes: str | None = Field(default=None, max_length=2000)


class UpdateTenantArgs(ReferenceArgs):
    role: Literal["admin", "operator", "auditor", "viewer"] | None = None
    rpm_limit: int | None = Field(default=None, ge=1, le=100_000)
    daily_budget_usd: float | None = Field(default=None, ge=0, le=1_000_000)
    notes: str | None = Field(default=None, max_length=2000)


class SetBudgetArgs(ReferenceArgs):
    daily_budget_usd: float | None = Field(default=None, ge=0, le=1_000_000)


class PolicyCreateArgs(BaseModel):
    model_config = {"extra": "forbid"}
    name: str = Field(min_length=2, max_length=120)
    description: str | None = None
    priority: int = Field(default=100, ge=0, le=10_000)
    match_pattern: str = Field(default="*", min_length=1, max_length=160)
    strategy: Literal["local", "cloud", "auto", "cost_aware"] = "auto"
    local_model: str | None = Field(default=None, max_length=160)
    cloud_model: str | None = Field(default=None, max_length=160)
    max_cost_per_million: float | None = Field(default=None, ge=0)
    require_approval: bool = False


class PolicyUpdateArgs(BaseModel):
    model_config = {"extra": "forbid"}
    name: str = Field(min_length=2, max_length=120)
    description: str | None = None
    priority: int | None = Field(default=None, ge=0, le=10_000)
    match_pattern: str | None = Field(default=None, min_length=1, max_length=160)
    strategy: Literal["local", "cloud", "auto", "cost_aware"] | None = None
    local_model: str | None = Field(default=None, max_length=160)
    cloud_model: str | None = Field(default=None, max_length=160)
    max_cost_per_million: float | None = Field(default=None, ge=0)
    require_approval: bool | None = None
    is_active: bool | None = None


class PolicyDeleteArgs(BaseModel):
    model_config = {"extra": "forbid"}
    name: str = Field(min_length=2, max_length=120)


# ------------------------------------------------------------------- context
@dataclass
class ToolContext:
    session: AsyncSession
    actor: TenantKey
    app_state: Any | None = None

    @property
    def registry_sync(self) -> Any | None:
        return getattr(self.app_state, "registry_sync", None) if self.app_state is not None else None

    @property
    def health(self) -> Any | None:
        return getattr(self.app_state, "health", None) if self.app_state is not None else None

    @property
    def hardware(self) -> Any | None:
        return getattr(self.app_state, "hardware", None) if self.app_state is not None else None


Handler = Callable[[ToolContext, Any], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    args_model: type[BaseModel]
    handler: Handler

    def schema(self) -> dict[str, Any]:
        return self.args_model.model_json_schema()


# ------------------------------------------------------------------- helpers
def tenant_public(tenant: TenantKey) -> dict[str, Any]:
    return {
        "id": tenant.id,
        "name": tenant.name,
        "role": tenant.role,
        "key_prefix": tenant.key_prefix,
        "is_active": tenant.is_active,
        "rpm_limit": tenant.rpm_limit,
        "daily_budget_usd": tenant.daily_budget_usd,
        "spent_usd": round(tenant.spent_usd, 6),
        "budget_remaining": tenant.budget_remaining,
        "created_at": tenant.created_at.isoformat() + "Z",
        "last_used_at": tenant.last_used_at.isoformat() + "Z" if tenant.last_used_at else None,
    }


def policy_public(policy: RoutingPolicy) -> dict[str, Any]:
    return {
        "id": policy.id,
        "name": policy.name,
        "description": policy.description,
        "priority": policy.priority,
        "match_pattern": policy.match_pattern,
        "strategy": policy.strategy,
        "local_model": policy.local_model,
        "cloud_model": policy.cloud_model,
        "max_cost_per_million": policy.max_cost_per_million,
        "require_approval": policy.require_approval,
        "is_active": policy.is_active,
    }


async def resolve_tenant(
    session: AsyncSession,
    *,
    name: str | None = None,
    tenant_id: str | None = None,
) -> TenantKey:
    tenant: TenantKey | None = None
    if tenant_id:
        tenant = await session.get(TenantKey, tenant_id)
    elif name:
        tenant = await session.scalar(select(TenantKey).where(TenantKey.name == name))
    if tenant is None:
        raise ToolArgumentError(f"tenant not found ({tenant_id or name})")
    return tenant


# ------------------------------------------------------------------ handlers
async def _system_status(context: ToolContext, _args: EmptyArgs) -> dict[str, Any]:
    settings = get_settings()
    session = context.session
    key_count = await session.scalar(select(func.count(TenantKey.id))) or 0
    active_keys = (
        await session.scalar(select(func.count(TenantKey.id)).where(TenantKey.is_active.is_(True))) or 0
    )
    model_count = await session.scalar(select(func.count(ModelCatalog.id))) or 0
    pending = (
        await session.scalar(
            select(func.count(ApprovalTicket.id)).where(ApprovalTicket.status == "pending")
        )
        or 0
    )

    providers: dict[str, Any] = {
        "local": {
            "enabled": True,
            "healthy": False,
            "detail": "health monitor unavailable",
            "model_count": 0,
        },
        "cloud": {
            "enabled": settings.cloud_enabled,
            "healthy": False,
            "detail": "health monitor unavailable",
            "model_count": 0,
        },
    }
    hardware: dict[str, Any] | None = None
    if context.health is not None:
        providers = context.health.snapshot()
    if context.hardware is not None:
        hardware = context.hardware.latest() or await context.hardware.sample()

    return {
        "version": settings.app_version,
        "environment": settings.environment,
        "providers": providers,
        "tenants": {"total": key_count, "active": active_keys},
        "models": model_count,
        "pending_approvals": pending,
        "hardware": _hardware_summary(hardware),
        "security": {"injection_action": settings.injection_action, "pii_action": settings.pii_action},
    }


def _hardware_summary(hardware: dict[str, Any] | None) -> dict[str, Any] | None:
    if not hardware:
        return None
    return {
        "cpu_percent": hardware.get("cpu", {}).get("percent"),
        "memory_percent": hardware.get("memory", {}).get("percent"),
        "disk_percent": hardware.get("disk", {}).get("percent"),
        "gpu": hardware.get("gpu", []),
    }


async def _list_models(context: ToolContext, args: ListModelsArgs) -> dict[str, Any]:
    statement = select(ModelCatalog).where(ModelCatalog.is_active.is_(True))
    if args.provider:
        statement = statement.where(ModelCatalog.provider == args.provider)
    rows = (await context.session.scalars(statement.order_by(ModelCatalog.provider, ModelCatalog.name))).all()
    return {
        "count": len(rows),
        "models": [
            {
                "provider": row.provider,
                "name": row.name,
                "family": row.family,
                "parameter_size": row.parameter_size,
                "context_length": row.context_length,
                "capabilities": row.capabilities,
            }
            for row in rows
        ],
    }


async def _list_tenants(context: ToolContext, _args: EmptyArgs) -> dict[str, Any]:
    rows = (await context.session.scalars(select(TenantKey).order_by(desc(TenantKey.created_at)))).all()
    return {"count": len(rows), "tenants": [tenant_public(row) for row in rows]}


async def _query_audit(context: ToolContext, args: QueryAuditArgs) -> dict[str, Any]:
    statement = select(AuditLog).order_by(desc(AuditLog.id)).limit(args.limit)
    if args.action:
        statement = statement.where(AuditLog.action == args.action)
    if args.status:
        statement = statement.where(AuditLog.status == args.status)
    rows = (await context.session.scalars(statement)).all()
    return {
        "count": len(rows),
        "entries": [
            {
                "id": row.id,
                "created_at": row.created_at.isoformat() + "Z",
                "tenant": row.tenant_name,
                "action": row.action,
                "status": row.status,
                "provider": row.provider,
                "model": row.model,
                "tokens": row.prompt_tokens + row.completion_tokens,
                "cost_usd": round(row.cost_usd, 8),
                "risk_score": row.risk_score,
            }
            for row in rows
        ],
    }


async def _list_policies(context: ToolContext, _args: EmptyArgs) -> dict[str, Any]:
    rows = (await context.session.scalars(select(RoutingPolicy).order_by(RoutingPolicy.priority))).all()
    return {"count": len(rows), "policies": [policy_public(row) for row in rows]}


async def _create_tenant(context: ToolContext, args: CreateTenantArgs) -> dict[str, Any]:
    tenant, secret = await create_tenant_key(
        context.session,
        name=args.name,
        role=args.role,
        rpm_limit=args.rpm_limit,
        daily_budget_usd=args.daily_budget_usd,
        notes=args.notes,
    )
    return {
        "tenant": tenant_public(tenant),
        "api_key": encrypt_secret(secret),
        "api_key_display": tenant.key_prefix,
        "warning": "The API key is encrypted at rest in this ticket and shown only to administrators. Store it immediately.",
    }


async def _update_tenant(context: ToolContext, args: UpdateTenantArgs) -> dict[str, Any]:
    tenant = await resolve_tenant(context.session, name=args.name, tenant_id=args.tenant_id)
    if args.role is not None:
        tenant.role = args.role
    if args.rpm_limit is not None:
        tenant.rpm_limit = args.rpm_limit
    if args.daily_budget_usd is not None:
        tenant.daily_budget_usd = args.daily_budget_usd
    if args.notes is not None:
        tenant.notes = args.notes
    context.session.add(tenant)
    await context.session.flush()
    return {"tenant": tenant_public(tenant), "updated": True}


async def _revoke_tenant(context: ToolContext, args: ReferenceArgs) -> dict[str, Any]:
    tenant = await resolve_tenant(context.session, name=args.name, tenant_id=args.tenant_id)
    await revoke_tenant_key(context.session, tenant, actor=context.actor.name)
    return {"tenant": tenant_public(tenant), "revoked": True}


async def _rotate_tenant_key(context: ToolContext, args: ReferenceArgs) -> dict[str, Any]:
    tenant = await resolve_tenant(context.session, name=args.name, tenant_id=args.tenant_id)
    _, secret = await rotate_tenant_key(context.session, tenant)
    return {
        "tenant": tenant_public(tenant),
        "api_key": encrypt_secret(secret),
        "api_key_display": tenant.key_prefix,
        "warning": "Previous key is invalid immediately. The new key is encrypted at rest in this ticket.",
    }


async def _set_tenant_budget(context: ToolContext, args: SetBudgetArgs) -> dict[str, Any]:
    tenant = await resolve_tenant(context.session, name=args.name, tenant_id=args.tenant_id)
    tenant.daily_budget_usd = args.daily_budget_usd
    context.session.add(tenant)
    await context.session.flush()
    return {
        "tenant": tenant_public(tenant),
        "daily_budget_usd": args.daily_budget_usd,
        "unlimited": args.daily_budget_usd is None,
    }


async def _create_routing_policy(context: ToolContext, args: PolicyCreateArgs) -> dict[str, Any]:
    duplicate = await context.session.scalar(select(RoutingPolicy).where(RoutingPolicy.name == args.name))
    if duplicate is not None:
        raise ToolArgumentError(f"a routing policy named '{args.name}' already exists")
    policy = RoutingPolicy(
        name=args.name,
        description=args.description,
        priority=args.priority,
        match_pattern=args.match_pattern,
        strategy=args.strategy,
        local_model=args.local_model,
        cloud_model=args.cloud_model,
        max_cost_per_million=args.max_cost_per_million,
        require_approval=args.require_approval,
        is_active=True,
    )
    context.session.add(policy)
    await context.session.flush()
    return {"policy": policy_public(policy), "created": True}


async def _update_routing_policy(context: ToolContext, args: PolicyUpdateArgs) -> dict[str, Any]:
    policy = await context.session.scalar(select(RoutingPolicy).where(RoutingPolicy.name == args.name))
    if policy is None:
        raise ToolArgumentError(f"routing policy '{args.name}' not found")
    for field in (
        "description",
        "priority",
        "match_pattern",
        "strategy",
        "local_model",
        "cloud_model",
        "max_cost_per_million",
        "require_approval",
        "is_active",
    ):
        value = getattr(args, field)
        if value is not None:
            setattr(policy, field, value)
    context.session.add(policy)
    await context.session.flush()
    return {"policy": policy_public(policy), "updated": True}


async def _delete_routing_policy(context: ToolContext, args: PolicyDeleteArgs) -> dict[str, Any]:
    policy = await context.session.scalar(select(RoutingPolicy).where(RoutingPolicy.name == args.name))
    if policy is None:
        raise ToolArgumentError(f"routing policy '{args.name}' not found")
    policy.is_active = False
    context.session.add(policy)
    await context.session.flush()
    return {"policy": policy_public(policy), "deleted": True, "soft_delete": True}


async def _trigger_registry_sync(context: ToolContext, _args: EmptyArgs) -> dict[str, Any]:
    sync = context.registry_sync
    if sync is None:
        raise ToolArgumentError("registry sync engine is unavailable")
    result = await sync.sync(context.session)
    return result.model_dump(mode="json")


async def _purge_expired_tickets(context: ToolContext, _args: EmptyArgs) -> dict[str, Any]:
    now = utcnow()
    rows = (
        await context.session.scalars(
            select(ApprovalTicket).where(
                ApprovalTicket.status == "pending", ApprovalTicket.expires_at < now
            )
        )
    ).all()
    for row in rows:
        row.status = "expired"
        context.session.add(row)
    await context.session.flush()
    return {"expired": len(rows)}


TOOLS: dict[str, ToolDefinition] = {
    "system_status": ToolDefinition(
        "system_status",
        "Read hardware, provider, database, tenant and approval health.",
        EmptyArgs,
        _system_status,
    ),
    "list_models": ToolDefinition(
        "list_models",
        "List catalogued local and cloud models, optionally filtered by provider.",
        ListModelsArgs,
        _list_models,
    ),
    "list_tenants": ToolDefinition(
        "list_tenants",
        "List tenants with budgets, spend and key prefixes (never secrets).",
        EmptyArgs,
        _list_tenants,
    ),
    "query_audit": ToolDefinition(
        "query_audit",
        "Read recent audit-ledger entries with optional action/status filters.",
        QueryAuditArgs,
        _query_audit,
    ),
    "list_policies": ToolDefinition(
        "list_policies",
        "List routing policies ordered by evaluation priority.",
        EmptyArgs,
        _list_policies,
    ),
    "create_tenant": ToolDefinition(
        "create_tenant",
        "Create a tenant API key with a role, RPM limit and daily budget.",
        CreateTenantArgs,
        _create_tenant,
    ),
    "update_tenant": ToolDefinition(
        "update_tenant",
        "Update a tenant's role, RPM limit, daily budget or notes.",
        UpdateTenantArgs,
        _update_tenant,
    ),
    "revoke_tenant": ToolDefinition(
        "revoke_tenant",
        "Permanently revoke a tenant key.",
        ReferenceArgs,
        _revoke_tenant,
    ),
    "rotate_tenant_key": ToolDefinition(
        "rotate_tenant_key",
        "Rotate a tenant key, invalidating the previous secret immediately.",
        ReferenceArgs,
        _rotate_tenant_key,
    ),
    "set_tenant_budget": ToolDefinition(
        "set_tenant_budget",
        "Set or remove a tenant's daily USD budget cap.",
        SetBudgetArgs,
        _set_tenant_budget,
    ),
    "create_routing_policy": ToolDefinition(
        "create_routing_policy",
        "Create a local/cloud routing policy.",
        PolicyCreateArgs,
        _create_routing_policy,
    ),
    "update_routing_policy": ToolDefinition(
        "update_routing_policy",
        "Modify an existing routing policy by name.",
        PolicyUpdateArgs,
        _update_routing_policy,
    ),
    "delete_routing_policy": ToolDefinition(
        "delete_routing_policy",
        "Deactivate a routing policy by name (soft delete).",
        PolicyDeleteArgs,
        _delete_routing_policy,
    ),
    "trigger_registry_sync": ToolDefinition(
        "trigger_registry_sync",
        "Refresh local/cloud model catalogues and administrative knowledge now.",
        EmptyArgs,
        _trigger_registry_sync,
    ),
    "purge_expired_tickets": ToolDefinition(
        "purge_expired_tickets",
        "Mark all pending approval tickets past their expiry as expired.",
        EmptyArgs,
        _purge_expired_tickets,
    ),
}


def tool_catalog_payload() -> list[dict[str, Any]]:
    from app.security.rbac import TOOL_POLICIES

    catalog = []
    for tool in TOOLS.values():
        policy = TOOL_POLICIES.get(tool.name)
        catalog.append(
            {
                "name": tool.name,
                "description": tool.description,
                "permission": policy.min_role if policy else "admin",
                "parameters": tool.schema(),
                "requires_approval": policy.requires_approval if policy else True,
                "risk_level": policy.risk_level if policy else "critical",
            }
        )
    return catalog


def validate_arguments(tool_name: str, arguments: dict[str, Any]) -> BaseModel:
    definition = TOOLS.get(tool_name)
    if definition is None:
        raise ToolArgumentError(f"unknown tool '{tool_name}'")
    try:
        return definition.args_model.model_validate(arguments or {})
    except ValidationError as exc:
        details = "; ".join(f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors())
        raise ToolArgumentError(f"invalid arguments for '{tool_name}': {details}") from exc


def scrub_arguments(arguments: dict[str, Any]) -> dict[str, Any]:
    """Audit-safe argument copy: drop anything that looks like a secret."""
    safe: dict[str, Any] = {}
    for key, value in arguments.items():
        if any(secret in key.lower() for secret in ("key", "secret", "password", "token")):
            safe[key] = "[redacted]"
        elif isinstance(value, (str, int, float, bool)) or value is None:
            safe[key] = value
        else:
            safe[key] = json.loads(json.dumps(value, default=str)) if value is not None else None
    return safe
