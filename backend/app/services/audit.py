"""Audit-ledger writer."""

from __future__ import annotations

from typing import Any

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog

_SENSITIVE_HEADERS = {"authorization", "x-api-key", "cookie"}


def client_ip(request: Request | None) -> str | None:
    if request is None:
        return None
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


async def write_audit(
    session: AsyncSession,
    *,
    action: str,
    tenant_key_id: str | None = None,
    tenant_name: str | None = None,
    resource: str | None = None,
    status: str = "success",
    request: Request | None = None,
    provider: str | None = None,
    model: str | None = None,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    cost_usd: float = 0.0,
    latency_ms: float = 0.0,
    risk_score: float = 0.0,
    detail: dict[str, Any] | None = None,
    request_id: str | None = None,
) -> AuditLog:
    """Append an audit entry.  The caller owns the transaction."""
    entry = AuditLog(
        action=action,
        tenant_key_id=tenant_key_id,
        tenant_name=tenant_name,
        resource=resource,
        status=status,
        ip_address=client_ip(request),
        provider=provider,
        model=model,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cost_usd=round(cost_usd, 8),
        latency_ms=round(latency_ms, 2),
        risk_score=round(risk_score, 4),
        detail=detail or {},
    )
    if request_id:
        entry.request_id = request_id
    session.add(entry)
    await session.flush()
    return entry


def sanitize_headers(headers: dict[str, str]) -> dict[str, str]:
    return {key: ("[redacted]" if key.lower() in _SENSITIVE_HEADERS else value) for key, value in headers.items()}
