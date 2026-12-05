"""Input-aware hybrid routing and dynamic local-model resolution."""

from __future__ import annotations

from types import SimpleNamespace

from app.router import HybridRouter, RoutingEnvironment
from app.telemetry.health import ProviderHealthMonitor
from conftest import ADMIN_HEADERS

CATALOG_ENV = RoutingEnvironment(
    local_healthy=True,
    cloud_enabled=True,
    cloud_healthy=True,
    local_models=("gemma3:1b", "llama3.1:latest"),
    cloud_models=("gpt-4o-mini",),
    default_local_model="not-installed",
    default_cloud_model="gpt-4o-mini",
)

LOCAL_FIRST = [
    SimpleNamespace(
        name="local-first",
        is_active=True,
        priority=100,
        match_pattern="*",
        strategy="auto",
        local_model=None,
        cloud_model=None,
        max_cost_per_million=None,
        require_approval=False,
    )
]

HYBRID_AUTO = [
    SimpleNamespace(
        name="hybrid_auto",
        is_active=True,
        priority=100,
        match_pattern="*",
        strategy="cost_aware",
        local_model=None,
        cloud_model=None,
        max_cost_per_million=None,
        require_approval=False,
    )
]


def test_missing_configured_local_model_resolves_to_first_active_catalog_model() -> None:
    router = HybridRouter(local_default="not-installed", cloud_default="gpt-4o-mini")

    decision = router.choose("auto", LOCAL_FIRST, CATALOG_ENV, prompt="hello")

    assert decision.provider == "local"
    assert decision.model == "gemma3:1b"

    requested_missing = router.choose("not-installed", LOCAL_FIRST, CATALOG_ENV, prompt="hello")
    assert requested_missing.provider == "local"
    assert requested_missing.model == "gemma3:1b"


def test_provider_health_monitor_resolves_local_default_against_catalog() -> None:
    monitor = ProviderHealthMonitor()

    resolved = monitor.resolve_local_default(
        "not-installed",
        catalog_models=["gemma3:1b", "llama3.1:latest"],
    )

    assert resolved == "gemma3:1b"


def test_hybrid_auto_routes_simple_prompt_local_and_complex_prompt_cloud() -> None:
    router = HybridRouter(local_default="gemma3:1b", cloud_default="gpt-4o-mini")

    simple = router.choose(
        "auto",
        LOCAL_FIRST,
        CATALOG_ENV,
        prompt="What is the capital of France?",
    )
    assert simple.provider == "local"
    assert simple.route_reason == "local-privacy-or-routine"

    complex_prompt = (
        "Design a distributed architecture and implementation plan. "
        "Compare tradeoffs, implement the code, write tests, and analyze scalability."
    )
    complex = router.choose("auto", LOCAL_FIRST, CATALOG_ENV, prompt=complex_prompt)
    assert complex.provider == "cloud"
    assert complex.model == "gpt-4o-mini"
    assert complex.route_reason == "cloud-complex-reasoning"

    hybrid_auto = router.choose("auto", HYBRID_AUTO, CATALOG_ENV, prompt=complex_prompt)
    assert hybrid_auto.provider == "cloud"


def test_pii_forces_local_even_for_complex_prompt() -> None:
    router = HybridRouter(local_default="gemma3:1b", cloud_default="gpt-4o-mini")

    decision = router.choose(
        "auto",
        LOCAL_FIRST,
        CATALOG_ENV,
        prompt="Design an architecture for my email address user@example.com",
        pii_findings=[{"kind": "email", "start": 24, "end": 40}],
    )

    assert decision.provider == "local"
    assert decision.route_reason == "local-privacy-or-routine"


def test_complex_prompt_falls_back_to_local_when_cloud_unavailable_or_over_budget() -> None:
    router = HybridRouter(local_default="gemma3:1b", cloud_default="gpt-4o-mini")
    prompt = "Analyze this architecture and implement a multi-step migration plan with code."

    no_cloud = RoutingEnvironment(
        local_healthy=True,
        cloud_enabled=False,
        cloud_healthy=False,
        local_models=("gemma3:1b",),
        cloud_models=(),
    )
    disabled = router.choose("auto", LOCAL_FIRST, no_cloud, prompt=prompt)
    assert disabled.provider == "local"
    assert disabled.route_reason == "local-fallback"
    assert disabled.degraded is True

    over_budget = router.choose("auto", LOCAL_FIRST, CATALOG_ENV, prompt=prompt, cloud_within_budget=False)
    assert over_budget.provider == "local"
    assert over_budget.route_reason == "local-fallback"
    assert over_budget.degraded is True


def test_explicit_local_and_cloud_prefixes_are_clean_overrides() -> None:
    router = HybridRouter(local_default="gemma3:1b", cloud_default="gpt-4o-mini")
    complex_prompt = "Design a distributed architecture and implement code."

    local = router.choose("local/gemma3:1b", LOCAL_FIRST, CATALOG_ENV, prompt=complex_prompt)
    assert local.provider == "local"
    assert local.fallback_provider is None

    cloud = router.choose("cloud/gpt-4o-mini", LOCAL_FIRST, CATALOG_ENV, prompt="hello")
    assert cloud.provider == "cloud"


def test_post_policies_mode_switches_local_first_strategy(client) -> None:
    modes = {
        "local_only": "local",
        "hybrid_auto": "auto",
        "cloud_preferred": "cloud",
    }
    for mode, strategy in modes.items():
        response = client.post("/api/policies/mode", json={"mode": mode}, headers=ADMIN_HEADERS)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["name"] == "local-first"
        assert body["strategy"] == strategy
        assert body["is_active"] is True

    policies = client.get("/api/policies", headers=ADMIN_HEADERS).json()
    local_first = next(p for p in policies if p["name"] == "local-first")
    assert local_first["strategy"] == "cloud"

    invalid = client.post("/api/policies/mode", json={"mode": "quantum"}, headers=ADMIN_HEADERS)
    assert invalid.status_code == 422

def test_gateway_emits_route_reason_headers_for_hybrid_auto(client) -> None:
    from conftest import auth, create_tenant, set_health

    set_health(local=True, cloud=True)
    client.post("/api/policies/mode", json={"mode": "hybrid_auto"}, headers=ADMIN_HEADERS)
    _, key = create_tenant(client)

    simple = client.post(
        "/v1/chat/completions",
        json={"model": "auto", "messages": [{"role": "user", "content": "What is 2+2?"}]},
        headers=auth(key),
    )
    assert simple.status_code == 200, simple.text

    assert simple.headers["x-aegis-provider"] == "local"
    assert simple.headers["x-aegis-route-reason"] == "local-privacy-or-routine"

    complex = client.post(
        "/v1/chat/completions",
        json={
            "model": "auto",
            "messages": [
                {
                    "role": "user",
                    "content": "Design a distributed architecture and implement a multi-step migration plan with code.",
                }
            ],
        },
        headers=auth(key),
    )
    assert complex.status_code == 200, complex.text
    assert complex.headers["x-aegis-provider"] == "cloud"
    assert complex.headers["x-aegis-route-reason"] == "cloud-complex-reasoning"


def test_gateway_over_budget_complex_hybrid_uses_local_fallback(client) -> None:
    from conftest import auth, create_tenant, set_health

    set_health(local=True, cloud=True)
    _, key = create_tenant(client, daily_budget_usd=0.0)

    response = client.post(
        "/v1/chat/completions",
        json={
            "model": "auto",
            "messages": [
                {
                    "role": "user",
                    "content": "Analyze this architecture and implement a multi-step migration plan with code.",
                }
            ],
        },
        headers=auth(key),
    )

    assert response.status_code == 200, response.text
    assert response.headers["x-aegis-provider"] == "local"
    assert response.headers["x-aegis-route-reason"] == "local-fallback"
    assert response.headers["x-aegis-degraded"] == "true"


