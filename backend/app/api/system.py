"""System configuration and capabilities API."""

from __future__ import annotations

import time

from fastapi import APIRouter, Depends, Request

from app.admin_agent.tools import tool_catalog_payload
from app.config import get_settings
from app.models import TenantKey
from app.schemas.internal import HealthResponse, TenantKeyOut
from app.security import require_role

router = APIRouter(prefix="/api/system", tags=["System"])


@router.get("/me", response_model=TenantKeyOut)
async def whoami(actor: TenantKey = Depends(require_role("viewer"))) -> TenantKeyOut:
    """Return the identity behind the presented key (used by Mission Control)."""
    out = TenantKeyOut.model_validate(actor)
    out.budget_remaining = actor.budget_remaining
    return out


@router.get("/config")
async def system_config(
    actor: TenantKey = Depends(require_role("viewer")),
) -> dict[str, object]:
    settings = get_settings()
    return {
        "config": settings.safe_summary(),
        "limits": {
            "max_request_tokens": settings.max_request_tokens,
            "max_response_tokens": settings.max_response_tokens,
            "max_messages_per_request": settings.max_messages_per_request,
            "default_rpm_limit": settings.default_rpm_limit,
            "default_daily_budget_usd": settings.default_daily_budget_usd,
            "hitl_ticket_ttl_minutes": settings.hitl_ticket_ttl_minutes,
        },
        "security": {
            "injection_action": settings.injection_action,
            "injection_block_threshold": settings.injection_block_threshold,
            "pii_action": settings.pii_action,
        },
        "roles": {
            "viewer": ["dashboard:read", "telemetry:read", "registry:read", "policies:read"],
            "auditor": ["audit:read", "keys:read", "hitl:read"],
            "operator": ["copilot:use", "registry:sync"],
            "admin": ["keys:write", "policies:write", "hitl:decide"],
        },
        "tools": tool_catalog_payload(),
    }


@router.get("/health", response_model=HealthResponse)
async def system_health(
    request: Request,
    actor: TenantKey = Depends(require_role("viewer")),
) -> HealthResponse:
    from app.database import check_database

    settings = get_settings()
    health = getattr(request.app.state, "health", None)
    db_ok = await check_database()
    uptime = getattr(request.app.state, "started_monotonic", None)

    uptime_seconds = round(time.monotonic() - uptime, 2) if uptime else 0.0
    return HealthResponse(
        status="ok" if db_ok else "degraded",
        version=settings.app_version,
        environment=settings.environment,
        database=db_ok,
        cloud_enabled=settings.cloud_enabled,
        ollama_healthy=bool(health and health.local_healthy),
        uptime_seconds=uptime_seconds,
    )
