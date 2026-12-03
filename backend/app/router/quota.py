"""FinOps quota enforcement (daily budget + sliding-window RPM)."""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict, deque
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.database import utcnow
from app.models import TenantKey


@dataclass
class QuotaDecision:
    allowed: bool
    reason: str = ""
    code: str | None = None
    remaining_budget_usd: float | None = None
    remaining_rpm: int = 0
    retry_after_seconds: int = 0
    estimated_cost_usd: float = 0.0

    def as_dict(self) -> dict[str, object]:
        return {
            "allowed": self.allowed,
            "reason": self.reason,
            "code": self.code,
            "remaining_budget_usd": self.remaining_budget_usd,
            "remaining_rpm": self.remaining_rpm,
            "retry_after_seconds": self.retry_after_seconds,
            "estimated_cost_usd": self.estimated_cost_usd,
        }


class FinOpsQuotaManager:
    """Per-tenant budget and rate enforcement.

    Budget counters live in SQLite (surviving restarts); the RPM window is an
    in-process sliding window.  The gateway is designed to run as a single
    writer per SQLite database; horizontally scaling requires moving the RPM
    window to Redis, which is called out in ARCHITECTURE.md.
    """

    def __init__(self, window_seconds: int = 60, clock=time.monotonic) -> None:
        self.window_seconds = window_seconds
        self._clock = clock
        self._windows: dict[str, deque[float]] = defaultdict(deque)
        self._lock = asyncio.Lock()

    def _reset_if_new_day(self, tenant: TenantKey) -> None:
        now = utcnow()
        if tenant.spend_reset_at.date() < now.date():
            tenant.spent_usd = 0.0
            tenant.spend_reset_at = now

    def _prune(self, key_id: str, now: float) -> deque[float]:
        window = self._windows[key_id]
        cutoff = now - self.window_seconds
        while window and window[0] <= cutoff:
            window.popleft()
        return window

    async def check(
        self,
        session: AsyncSession,
        tenant: TenantKey,
        *,
        estimated_cost_usd: float = 0.0,
    ) -> QuotaDecision:
        self._reset_if_new_day(tenant)
        async with self._lock:
            now = self._clock()
            window = self._prune(tenant.id, now)
            used = len(window)

            if tenant.rpm_limit > 0 and used >= tenant.rpm_limit:
                retry_after = max(1, int(self.window_seconds - (now - window[0]))) if window else self.window_seconds
                return QuotaDecision(
                    allowed=False,
                    reason=f"Rate limit exceeded: {used}/{tenant.rpm_limit} requests per minute.",
                    code="rate_limit_exceeded",
                    remaining_budget_usd=tenant.budget_remaining,
                    remaining_rpm=0,
                    retry_after_seconds=retry_after,
                )

            if tenant.daily_budget_usd is not None:
                remaining = max(0.0, tenant.daily_budget_usd - tenant.spent_usd)
                if estimated_cost_usd > remaining + 1e-9:
                    return QuotaDecision(
                        allowed=False,
                        reason=(
                            f"Daily budget exceeded: ${tenant.spent_usd:.4f} spent, "
                            f"${tenant.daily_budget_usd:.2f} cap, ${estimated_cost_usd:.4f} required."
                        ),
                        code="budget_exceeded",
                        remaining_budget_usd=remaining,
                        remaining_rpm=max(0, tenant.rpm_limit - used),
                        estimated_cost_usd=estimated_cost_usd,
                    )

            window.append(now)
            return QuotaDecision(
                allowed=True,
                remaining_budget_usd=tenant.budget_remaining,
                remaining_rpm=max(0, tenant.rpm_limit - len(window)),
                estimated_cost_usd=estimated_cost_usd,
            )

    async def record_usage(
        self,
        session: AsyncSession,
        tenant: TenantKey,
        *,
        cost_usd: float,
        prompt_tokens: int,
        completion_tokens: int,
    ) -> None:
        self._reset_if_new_day(tenant)
        tenant.spent_usd = round(tenant.spent_usd + max(0.0, cost_usd), 8)
        tenant.last_used_at = utcnow()
        session.add(tenant)
        await session.flush()

    def snapshot(self) -> dict[str, int]:
        now = self._clock()
        return {key_id: len(self._prune(key_id, now)) for key_id in list(self._windows)}

    def reset(self, tenant_id: str | None = None) -> None:
        if tenant_id is None:
            self._windows.clear()
        else:
            self._windows.pop(tenant_id, None)


quota_manager = FinOpsQuotaManager()
