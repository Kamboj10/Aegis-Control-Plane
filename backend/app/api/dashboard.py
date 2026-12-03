"""Mission Control dashboard aggregation."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_session, utcnow
from app.models import ApprovalTicket, AuditLog, ModelCatalog, TenantKey
from app.schemas.internal import AuditOut, DashboardOverview, ProviderStatus, TimePoint
from app.security import require_role, role_at_least
from app.config import get_settings

router = APIRouter(prefix="/api/dashboard", tags=["Dashboard"])

GATEWAY_ACTIONS = ("chat.completions", "embeddings")
BUCKETS = 12
BUCKET_HOURS = 2


def _provider_statuses(request: Request) -> list[ProviderStatus]:
    health = getattr(request.app.state, "health", None)
    if health is None:
        return []
    return [
        ProviderStatus(
            name=item["name"],
            healthy=bool(item["healthy"]),
            detail=item.get("detail"),
            latency_ms=item.get("latency_ms"),
            enabled=bool(item.get("enabled", True)),
            models=int(item.get("model_count") or 0),
        )
        for item in health.snapshot().values()
    ]


@router.get("/overview", response_model=DashboardOverview)
async def overview(
    request: Request,
    actor: TenantKey = Depends(require_role("viewer")),
    session: AsyncSession = Depends(get_session),
) -> DashboardOverview:
    now = utcnow()
    since = now - timedelta(hours=24)

    gateway_rows = (
        await session.scalars(
            select(AuditLog)
            .where(AuditLog.action.in_(GATEWAY_ACTIONS), AuditLog.created_at >= since)
            .order_by(AuditLog.id.desc())
            .limit(5000)
        )
    ).all()

    requests_24h = len(gateway_rows)
    errors_24h = sum(1 for row in gateway_rows if row.status in {"error", "blocked", "cancelled"})
    cost_24h = round(sum(row.cost_usd for row in gateway_rows), 8)
    tokens_24h = sum(row.prompt_tokens + row.completion_tokens for row in gateway_rows)
    latency_values = [row.latency_ms for row in gateway_rows if row.latency_ms > 0]
    avg_latency = round(sum(latency_values) / len(latency_values), 2) if latency_values else 0.0
    local_requests = sum(1 for row in gateway_rows if row.provider == "local")
    cloud_requests = sum(1 for row in gateway_rows if row.provider == "cloud")

    blocked_24h = int(
        await session.scalar(
            select(func.count(AuditLog.id)).where(
                AuditLog.created_at >= since, AuditLog.status == "blocked"
            )
        )
        or 0
    )
    total_keys = int(await session.scalar(select(func.count(TenantKey.id))) or 0)
    active_keys = int(
        await session.scalar(
            select(func.count(TenantKey.id)).where(
                TenantKey.is_active.is_(True), TenantKey.revoked_at.is_(None)
            )
        )
        or 0
    )
    pending = int(
        await session.scalar(
            select(func.count(ApprovalTicket.id)).where(ApprovalTicket.status == "pending")
        )
        or 0
    )
    catalog_models = int(
        await session.scalar(select(func.count(ModelCatalog.id)).where(ModelCatalog.is_active.is_(True))) or 0
    )

    # ------------------------------------------------------------ timeseries
    timeseries: list[TimePoint] = []
    bucket_span = timedelta(hours=BUCKET_HOURS)
    base = now - timedelta(hours=BUCKET_HOURS * BUCKETS)
    counters: dict[int, dict[str, float]] = defaultdict(lambda: {"requests": 0, "errors": 0, "cost_usd": 0.0, "tokens": 0})
    for row in gateway_rows:
        age = (row.created_at - base).total_seconds()
        if age < 0:
            continue
        index = min(BUCKETS - 1, int(age // (BUCKET_HOURS * 3600)))
        bucket = counters[index]
        bucket["requests"] += 1
        if row.status in {"error", "blocked", "cancelled"}:
            bucket["errors"] += 1
        bucket["cost_usd"] += row.cost_usd
        bucket["tokens"] += row.prompt_tokens + row.completion_tokens
    for index in range(BUCKETS):
        start = base + bucket_span * index
        bucket = counters.get(index, {"requests": 0, "errors": 0, "cost_usd": 0.0, "tokens": 0})
        timeseries.append(
            TimePoint(
                bucket=start.strftime("%Y-%m-%dT%H:00"),
                requests=int(bucket["requests"]),
                errors=int(bucket["errors"]),
                cost_usd=round(float(bucket["cost_usd"]), 6),
                tokens=int(bucket["tokens"]),
            )
        )

    # ---------------------------------------------------------------- models
    model_counter: Counter[str] = Counter()
    model_cost: Counter[str] = Counter()
    for row in gateway_rows:
        if row.model:
            model_counter[row.model] += 1
            model_cost[row.model] += row.cost_usd
    top_models = [
        {
            "model": model,
            "requests": count,
            "cost_usd": round(model_cost[model], 6),
        }
        for model, count in model_counter.most_common(6)
    ]

    recent_rows = (
        await session.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(8))
    ).all()

    hardware = getattr(request.app.state, "hardware", None)
    hardware_payload = hardware.latest() if hardware is not None else None
    if hardware_payload is None and hardware is not None:
        hardware_payload = await hardware.sample()

    settings = get_settings()
    return DashboardOverview(
        generated_at=now,
        requests_24h=requests_24h,
        errors_24h=errors_24h,
        cost_24h_usd=cost_24h,
        tokens_24h=tokens_24h,
        active_keys=active_keys,
        total_keys=total_keys,
        pending_approvals=pending,
        catalog_models=catalog_models,
        local_requests_24h=local_requests,
        cloud_requests_24h=cloud_requests,
        blocked_24h=blocked_24h,
        avg_latency_ms=avg_latency,
        providers=_provider_statuses(request),
        hardware=hardware_payload or {},
        timeseries=timeseries,
        top_models=top_models,
        recent_audit=[AuditOut.model_validate(row) for row in recent_rows] if role_at_least(actor.role, "auditor") else [],
    )

