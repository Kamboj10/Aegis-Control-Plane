"""Routing-policy administration."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_session, utcnow
from app.models import RoutingPolicy, TenantKey
from app.schemas.internal import MessageResponse, PolicyCreate, PolicyOut, PolicyUpdate
from app.security import require_admin, require_role
from app.services import write_audit

router = APIRouter(prefix="/api/policies", tags=["Routing Policies"])

PolicyMode = Literal["local_only", "hybrid_auto", "cloud_preferred"]
_MODE_STRATEGY = {
    "local_only": "local",
    "hybrid_auto": "auto",
    "cloud_preferred": "cloud",
}


class PolicyModeRequest(BaseModel):
    mode: PolicyMode


async def _get_or_404(session: AsyncSession, policy_id: str) -> RoutingPolicy:
    policy = await session.get(RoutingPolicy, policy_id)
    if policy is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"policy '{policy_id}' not found")
    return policy


@router.get("", response_model=list[PolicyOut])
async def list_policies(
    include_inactive: bool = True,
    actor: TenantKey = Depends(require_role("viewer")),
    session: AsyncSession = Depends(get_session),
) -> list[PolicyOut]:
    statement = select(RoutingPolicy).order_by(RoutingPolicy.priority, RoutingPolicy.name)
    if not include_inactive:
        statement = statement.where(RoutingPolicy.is_active.is_(True))
    rows = (await session.scalars(statement)).all()
    return [PolicyOut.model_validate(row) for row in rows]


@router.post("", response_model=PolicyOut, status_code=status.HTTP_201_CREATED)
async def create_policy(
    payload: PolicyCreate,
    request: Request,
    actor: TenantKey = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> PolicyOut:
    duplicate = await session.scalar(select(RoutingPolicy).where(RoutingPolicy.name == payload.name))
    if duplicate is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"policy '{payload.name}' already exists")
    policy = RoutingPolicy(
        name=payload.name,
        description=payload.description,
        priority=payload.priority,
        match_pattern=payload.match_pattern,
        strategy=payload.strategy,
        local_model=payload.local_model,
        cloud_model=payload.cloud_model,
        max_cost_per_million=payload.max_cost_per_million,
        require_approval=payload.require_approval,
        is_active=payload.is_active,
    )
    session.add(policy)
    await session.flush()
    await write_audit(
        session,
        action="policies.created",
        tenant_key_id=actor.id,
        tenant_name=actor.name,
        resource=policy.id,
        request=request,
        detail={
            "name": policy.name,
            "priority": policy.priority,
            "match_pattern": policy.match_pattern,
            "strategy": policy.strategy,
        },
    )
    await session.commit()
    return PolicyOut.model_validate(policy)


@router.post("/mode", response_model=PolicyOut)
async def set_policy_mode(
    payload: PolicyModeRequest,
    request: Request,
    actor: TenantKey = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> PolicyOut:
    """Switch the active default local-first policy in one operation."""
    mode = payload.mode
    strategy = _MODE_STRATEGY[mode]

    policy = await session.scalar(select(RoutingPolicy).where(RoutingPolicy.name == "local-first"))
    if policy is None:
        policy = RoutingPolicy(
            name="local-first",
            description="Default local-first hybrid routing policy.",
            priority=100,
            match_pattern="*",
            strategy=strategy,
            require_approval=False,
            is_active=True,
        )
        session.add(policy)
    else:
        policy.strategy = strategy
        policy.is_active = True
        policy.updated_at = utcnow()
        session.add(policy)

    await session.flush()
    await write_audit(
        session,
        action="policies.mode_set",
        tenant_key_id=actor.id,
        tenant_name=actor.name,
        resource=policy.id,
        request=request,
        detail={"mode": mode, "strategy": strategy, "name": policy.name},
    )
    await session.commit()
    return PolicyOut.model_validate(policy)


@router.get("/{policy_id}", response_model=PolicyOut)
async def get_policy(
    policy_id: str,
    actor: TenantKey = Depends(require_role("viewer")),
    session: AsyncSession = Depends(get_session),
) -> PolicyOut:
    return PolicyOut.model_validate(await _get_or_404(session, policy_id))


@router.patch("/{policy_id}", response_model=PolicyOut)
async def update_policy(
    policy_id: str,
    payload: PolicyUpdate,
    request: Request,
    actor: TenantKey = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> PolicyOut:
    policy = await _get_or_404(session, policy_id)
    if payload.name and payload.name != policy.name:
        duplicate = await session.scalar(
            select(RoutingPolicy).where(RoutingPolicy.name == payload.name, RoutingPolicy.id != policy.id)
        )
        if duplicate is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"policy '{payload.name}' already exists")
    changes: dict[str, object] = {}
    for field in (
        "name",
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
        value = getattr(payload, field)
        if value is not None:
            setattr(policy, field, value)
            changes[field] = value
    policy.updated_at = utcnow()
    session.add(policy)
    await session.flush()
    await write_audit(
        session,
        action="policies.updated",
        tenant_key_id=actor.id,
        tenant_name=actor.name,
        resource=policy.id,
        request=request,
        detail={"name": policy.name, "changes": changes},
    )
    await session.commit()
    return PolicyOut.model_validate(policy)


@router.delete("/{policy_id}", response_model=MessageResponse)
async def delete_policy(
    policy_id: str,
    request: Request,
    actor: TenantKey = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> MessageResponse:
    policy = await _get_or_404(session, policy_id)
    policy.is_active = False
    policy.updated_at = utcnow()
    session.add(policy)
    await write_audit(
        session,
        action="policies.deleted",
        tenant_key_id=actor.id,
        tenant_name=actor.name,
        resource=policy.id,
        request=request,
        detail={"soft_delete": True},
    )
    await session.commit()
    return MessageResponse(ok=True, message=f"Policy '{policy.name}' deactivated.")
