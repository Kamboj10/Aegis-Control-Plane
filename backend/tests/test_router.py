"""Unit tests for the FinOps quota manager, circuit breaker and hybrid router."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest

from app.database import utcnow
from app.models import TenantKey
from app.router import (
    FinOpsQuotaManager,
    HybridRouter,
    LoopCircuitBreaker,
    RoutingEnvironment,
    request_fingerprint,
    select_policy,
)
from app.schemas.openai import ChatMessage


# --------------------------------------------------------------------- helpers
class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def make_tenant(**overrides) -> TenantKey:
    now = overrides.pop("spend_reset_at", utcnow())
    values = {
        "id": "tenant-unit",
        "name": "unit-tenant",
        "key_prefix": "sk-aegis-unit...abcd",
        "key_hash": "hash",
        "role": "operator",
        "is_active": True,
        "rpm_limit": 60,
        "daily_budget_usd": 5.0,
        "spent_usd": 0.0,
        "spend_reset_at": now,
    }
    values.update(overrides)
    return TenantKey(**values)


def policy(**overrides) -> SimpleNamespace:
    defaults = {
        "name": "test-policy",
        "is_active": True,
        "priority": 10,
        "match_pattern": "*",
        "strategy": "auto",
        "local_model": None,
        "cloud_model": None,
        "max_cost_per_million": None,
        "require_approval": False,
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


ENV = RoutingEnvironment(
    local_healthy=True,
    cloud_enabled=True,
    cloud_healthy=True,
    local_models=("llama3.1:latest", "nomic-embed-text:latest"),
    cloud_models=("gpt-4o-mini", "gpt-4o"),
)

UNHEALTHY_LOCAL = RoutingEnvironment(
    local_healthy=False,
    cloud_enabled=True,
    cloud_healthy=True,
    local_models=(),
    cloud_models=("gpt-4o-mini",),
)

NO_CLOUD = RoutingEnvironment(
    local_healthy=True,
    cloud_enabled=False,
    cloud_healthy=False,
    local_models=("llama3.1:latest",),
    cloud_models=(),
)

NOWHERE = RoutingEnvironment(
    local_healthy=False,
    cloud_enabled=False,
    cloud_healthy=False,
)


# ----------------------------------------------------------------------- quota
async def test_quota_allows_then_rate_limits_with_retry_after() -> None:
    clock = FakeClock()
    manager = FinOpsQuotaManager(window_seconds=60, clock=clock)
    tenant = make_tenant(rpm_limit=2)

    first = await manager.check(None, tenant)  # type: ignore[arg-type]
    second = await manager.check(None, tenant)  # type: ignore[arg-type]
    third = await manager.check(None, tenant)  # type: ignore[arg-type]

    assert first.allowed and second.allowed
    assert third.allowed is False
    assert third.code == "rate_limit_exceeded"
    assert third.retry_after_seconds >= 1
    assert third.remaining_rpm == 0

    clock.advance(61)
    recovered = await manager.check(None, tenant)  # type: ignore[arg-type]
    assert recovered.allowed is True


async def test_quota_blocks_request_that_exceeds_remaining_budget() -> None:
    manager = FinOpsQuotaManager(clock=FakeClock())
    tenant = make_tenant(rpm_limit=0, daily_budget_usd=0.50, spent_usd=0.40)

    denied = await manager.check(None, tenant, estimated_cost_usd=0.20)  # type: ignore[arg-type]
    assert denied.allowed is False
    assert denied.code == "budget_exceeded"
    assert denied.remaining_budget_usd == pytest.approx(0.1)

    allowed = await manager.check(None, tenant, estimated_cost_usd=0.05)  # type: ignore[arg-type]
    assert allowed.allowed is True


async def test_quota_resets_spend_when_the_day_rolls_over() -> None:
    manager = FinOpsQuotaManager(clock=FakeClock())
    tenant = make_tenant(
        rpm_limit=0,
        daily_budget_usd=1.0,
        spent_usd=100.0,
        spend_reset_at=utcnow() - timedelta(days=1),
    )

    decision = await manager.check(None, tenant)  # type: ignore[arg-type]
    assert decision.allowed is True
    assert tenant.spent_usd == 0.0


async def test_quota_snapshot_and_reset() -> None:
    manager = FinOpsQuotaManager(clock=FakeClock())
    tenant = make_tenant(id="snap-tenant")

    await manager.check(None, tenant)  # type: ignore[arg-type]
    assert manager.snapshot() == {"snap-tenant": 1}

    manager.reset("snap-tenant")
    assert manager.snapshot() == {}

    await manager.check(None, tenant)  # type: ignore[arg-type]
    manager.reset()
    assert manager.snapshot() == {}


# --------------------------------------------------------------------- circuit
def test_circuit_detects_identical_request_loops() -> None:
    clock = FakeClock()
    breaker = LoopCircuitBreaker(
        threshold=3, window_seconds=10, cooldown_seconds=5, failure_threshold=2, clock=clock
    )
    identity = "fingerprint-abc"

    for _ in range(3):
        assert breaker.check("key-1", identity).allowed is True

    tripped = breaker.check("key-1", identity)
    assert tripped.allowed is False
    assert tripped.code == "loop_detected"
    assert tripped.repeat_count == 4
    assert tripped.retry_after_seconds == 5

    during_cooldown = breaker.check("key-1", identity)
    assert during_cooldown.allowed is False
    assert during_cooldown.code == "circuit_open"

    clock.advance(6)
    assert breaker.check("key-1", identity).allowed is True


def test_circuit_trips_after_consecutive_provider_failures() -> None:
    clock = FakeClock()
    breaker = LoopCircuitBreaker(failure_threshold=2, clock=clock)
    breaker.record_failure("key-2", "timeout")
    assert breaker.check("key-2", "fp").allowed is True

    breaker.record_failure("key-2", "boom")
    tripped = breaker.check("key-2", "fp")
    assert tripped.allowed is False
    assert tripped.code == "circuit_open"
    assert "Provider failure circuit" in tripped.reason

    breaker.reset("key-2")
    assert breaker.check("key-2", "fp").allowed is True


def test_circuit_record_success_clears_failure_streak() -> None:
    breaker = LoopCircuitBreaker(failure_threshold=2)
    breaker.record_failure("key-3")
    breaker.record_success("key-3")
    breaker.record_failure("key-3")
    assert breaker.check("key-3", "fp").allowed is True


def test_circuit_state_reports_tracked_and_open() -> None:
    breaker = LoopCircuitBreaker(failure_threshold=2)
    breaker.check("key-4", "fp")
    breaker.record_failure("key-4")
    breaker.record_failure("key-4")
    state = breaker.state()
    assert state["tracked_keys"] >= 1
    assert state["open_circuits"] >= 1

    breaker.reset()
    assert breaker.state()["open_circuits"] == 0


def test_request_fingerprint_tracks_intent_not_history() -> None:
    base = [ChatMessage(role="user", content="  Summarize   THE LOGS ")]
    extended = [
        ChatMessage(role="assistant", content="earlier answer"),
        ChatMessage(role="user", content="summarize the logs"),
    ]
    assert request_fingerprint(base, "llama3.1") == request_fingerprint(extended, "llama3.1")
    assert request_fingerprint(base, "llama3.1") != request_fingerprint(base, "gpt-4o-mini")


# ---------------------------------------------------------------------- router
def make_router() -> HybridRouter:
    return HybridRouter(local_default="llama3.1", cloud_default="gpt-4o-mini")


def test_router_honours_explicit_local_prefix() -> None:
    decision = make_router().choose("local/llama3.1", [], ENV)
    assert decision.provider == "local"
    assert decision.model == "llama3.1:latest"
    assert decision.strategy == "explicit"
    assert decision.fallback_provider == "cloud"


def test_router_fails_local_prefix_over_to_cloud_when_ollama_down() -> None:
    decision = make_router().choose("local/llama3.1", [], UNHEALTHY_LOCAL)
    assert decision.provider == "cloud"
    assert decision.degraded is True
    assert "failed over to cloud" in decision.reason


def test_router_honours_explicit_cloud_prefix_and_prices() -> None:
    decision = make_router().choose("cloud/gpt-4o-mini", [], ENV)
    assert decision.provider == "cloud"
    assert decision.model == "gpt-4o-mini"
    assert decision.input_price_per_million > 0
    assert decision.fallback_provider == "local"


def test_router_falls_cloud_prefix_back_to_local_when_cloud_disabled() -> None:
    decision = make_router().choose("cloud/gpt-4o-mini", [], NO_CLOUD)
    assert decision.provider == "local"
    assert decision.degraded is True
    assert "failed back to local" in decision.reason


def test_router_local_policy_forces_ollama() -> None:
    decision = make_router().choose(
        "any-model", [policy(name="force-local", strategy="local", priority=1)], ENV
    )
    assert decision.provider == "local"
    assert decision.strategy == "local"
    assert decision.policy_name == "force-local"


def test_router_cloud_policy_forces_cloud_unless_price_cap_is_hit() -> None:
    expensive = make_router().choose(
        "gpt-4o",
        [policy(name="force-cloud", strategy="cloud", priority=1, match_pattern="gpt*")],
        ENV,
    )
    assert expensive.provider == "cloud"
    assert expensive.policy_name == "force-cloud"

    capped = make_router().choose(
        "gpt-4o-mini",
        [
            policy(
                name="budget-cloud",
                strategy="cloud",
                priority=1,
                match_pattern="gpt*",
                max_cost_per_million=0.01,
            )
        ],
        ENV,
    )
    assert capped.provider == "local"
    assert capped.degraded is True
    assert "exceeds policy cap" in capped.reason


def test_router_cost_aware_prefers_local_but_honours_named_cloud_model() -> None:
    policies = [policy(name="cost", strategy="cost_aware", priority=1)]

    local = make_router().choose("llama3.1", policies, ENV)
    assert local.provider == "local"
    assert local.strategy == "cost_aware"

    cloud = make_router().choose("gpt-4o-mini", policies, ENV)
    assert cloud.provider == "cloud"
    assert "explicitly named" in cloud.reason


def test_router_auto_local_first_and_unknown_model_fallback() -> None:
    router = make_router()
    assert router.choose("llama3.1", [], ENV).provider == "local"
    assert router.choose("gpt-4o-mini", [], ENV).provider == "cloud"

    unknown = router.choose("mystery-model", [], ENV)
    assert unknown.provider == "local"
    assert unknown.model == "llama3.1"
    assert "Unknown model" in unknown.reason

    failed_over = router.choose("llama3.1", [], UNHEALTHY_LOCAL)
    assert failed_over.provider == "cloud"
    assert failed_over.degraded is True

    nowhere = router.choose("llama3.1", [], NOWHERE)
    assert nowhere.provider == "local"
    assert nowhere.degraded is True


def test_select_policy_prefers_priority_then_wildcard() -> None:
    wildcard = policy(name="wildcard", priority=100)
    specific = policy(name="specific", priority=5, match_pattern="gpt*")
    inactive = policy(name="inactive", priority=1, match_pattern="gpt*", is_active=False)

    chosen = select_policy("gpt-4o-mini", [wildcard, specific, inactive])
    assert chosen is not None and chosen.name == "specific"

    fallback = select_policy("unknown", [specific])
    assert fallback is None

    wildcard_only = select_policy("unknown", [wildcard])
    assert wildcard_only is not None and wildcard_only.name == "wildcard"
    assert select_policy("unknown", [inactive]) is None


def test_route_decision_serializes_metadata() -> None:
    decision = make_router().choose("local/llama3.1", [], ENV)
    payload = decision.as_dict()
    assert payload["provider"] == "local"
    assert payload["strategy"] == "explicit"
    assert payload["fallback_provider"] == "cloud"
