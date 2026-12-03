"""Hybrid local/cloud routing engine.

Decision order:

1. Explicit ``local/`` or ``cloud/`` model prefixes are always honoured.
2. The highest-priority active routing policy whose glob matches the requested
   model wins.
3. ``local`` policy forces Ollama, ``cloud`` forces the proxy, ``auto`` prefers
   local when the model exists locally, and ``cost_aware`` prefers free local
   inference unless the local daemon is unavailable.
4. Health-aware fallback: if the chosen provider is down the other one is used.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from typing import Any, Literal

from app.services.pricing import price_for

Provider = Literal["local", "cloud"]


@dataclass(frozen=True)
class RoutingEnvironment:
    local_healthy: bool
    cloud_enabled: bool
    cloud_healthy: bool
    local_models: tuple[str, ...] = ()
    cloud_models: tuple[str, ...] = ()
    default_local_model: str = "llama3.1"
    default_cloud_model: str = "gpt-4o-mini"

    @property
    def cloud_available(self) -> bool:
        return self.cloud_enabled and self.cloud_healthy


@dataclass
class RouteDecision:
    provider: Provider
    model: str
    reason: str
    strategy: str = "auto"
    policy_name: str | None = None
    fallback_provider: Provider | None = None
    fallback_model: str | None = None
    degraded: bool = False
    require_approval: bool = False
    input_price_per_million: float = 0.0
    output_price_per_million: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "reason": self.reason,
            "strategy": self.strategy,
            "policy": self.policy_name,
            "fallback_provider": self.fallback_provider,
            "fallback_model": self.fallback_model,
            "degraded": self.degraded,
            "require_approval": self.require_approval,
        }


def _normalize(name: str | None) -> str:
    return (name or "").strip().lower()


def _strip_prefix(name: str) -> tuple[str | None, str]:
    for prefix in ("local/", "ollama/"):
        if name.startswith(prefix):
            return "local", name[len(prefix) :]
    for prefix in ("cloud/", "openai/"):
        if name.startswith(prefix):
            return "cloud", name[len(prefix) :]
    return None, name


def _find_model(requested: str, models: tuple[str, ...], fallback: str) -> tuple[str, bool]:
    """Return (model, exact_match). Comparison is case-insensitive."""
    lowered = {model.lower(): model for model in models}
    if requested and requested.lower() in lowered:
        return lowered[requested.lower()], True
    # Allow base-name matches for tagged Ollama models (llama3.1 -> llama3.1:latest).
    if requested:
        for lower, original in lowered.items():
            if lower.split(":", 1)[0] == requested.lower():
                return original, True
    return fallback, False


def _policy_candidates(name: str) -> list[str]:
    """Names a policy may match: the raw request plus its prefix-stripped form."""
    candidates = [name]
    _prefix, stripped = _strip_prefix(name)
    if stripped and stripped != name:
        candidates.append(stripped)
    return candidates


def select_policy(requested_model: str | None, policies: list[Any]) -> Any | None:
    """Pick the first active policy by priority, with a ``*`` fallback.

    ``local/`` and ``cloud/`` prefixes are ignored for matching so a policy can
    target the capability name regardless of how the caller routed it.
    """
    active = [policy for policy in policies if getattr(policy, "is_active", True)]
    active.sort(key=lambda policy: (getattr(policy, "priority", 100), getattr(policy, "name", "")))
    name = _normalize(requested_model)
    candidates = _policy_candidates(name) if name else []
    for policy in active:
        pattern = _normalize(getattr(policy, "match_pattern", "*")) or "*"
        if candidates and any(fnmatchcase(candidate, pattern) for candidate in candidates):
            return policy
    for policy in active:
        if _normalize(getattr(policy, "match_pattern", "")) == "*":
            return policy
    return None


class HybridRouter:
    def __init__(self, local_default: str, cloud_default: str) -> None:
        self.local_default = local_default
        self.cloud_default = cloud_default

    def choose(
        self,
        requested_model: str | None,
        policies: list[Any],
        env: RoutingEnvironment,
    ) -> RouteDecision:
        policy = select_policy(requested_model, policies)
        strategy = _normalize(getattr(policy, "strategy", "auto")) or "auto"
        policy_name = getattr(policy, "name", None)
        max_price = getattr(policy, "max_cost_per_million", None)
        require_approval = bool(getattr(policy, "require_approval", False))

        raw = (requested_model or "").strip()
        prefix_provider, unprefixed = _strip_prefix(_normalize(raw))
        requested = unprefixed if raw else ""

        local_fallback = getattr(policy, "local_model", None) or self.local_default
        cloud_fallback = getattr(policy, "cloud_model", None) or self.cloud_default
        local_model, local_exact = _find_model(requested, env.local_models, local_fallback)
        cloud_model, cloud_exact = _find_model(requested, env.cloud_models, cloud_fallback)
        cloud_available = env.cloud_available
        local_available = env.local_healthy

        # ---------------------------------------------------------- explicit
        if prefix_provider == "local":
            if local_available:
                return self._decision("local", local_model, "Explicit local/ prefix honoured.", "explicit", policy_name, env, require_approval, cloud_fallback)
            if cloud_available:
                return self._decision(
                    "cloud",
                    cloud_model,
                    "Local prefix requested but Ollama is unreachable; failed over to cloud.",
                    "explicit",
                    policy_name,
                    env,
                    require_approval,
                    None,
                    degraded=True,
                )
            return self._decision("local", local_model, "Local prefix requested; no healthy provider.", "explicit", policy_name, env, require_approval, None, degraded=True)

        if prefix_provider == "cloud":
            if cloud_available:
                decision = self._decision("cloud", cloud_model, "Explicit cloud/ prefix honoured.", "explicit", policy_name, env, require_approval, local_model)
                return self._apply_price_cap(decision, max_price, local_model, local_available, env, policy_name, require_approval)
            if local_available:
                return self._decision(
                    "local",
                    local_model,
                    "Cloud requested but no master key/health; failed back to local Ollama.",
                    "explicit",
                    policy_name,
                    env,
                    require_approval,
                    None,
                    degraded=True,
                )
            return self._decision("local", local_model, "Cloud requested; cloud disabled and local unhealthy.", "explicit", policy_name, env, require_approval, None, degraded=True)

        # ---------------------------------------------------------- policy
        if strategy == "local":
            decision = self._decision("local", local_model, f"Policy '{policy_name}' forces local inference.", strategy, policy_name, env, require_approval, cloud_fallback)
            return self._fallback_if_unhealthy(decision, env, policy, require_approval)

        if strategy == "cloud":
            if not cloud_available:
                if local_available:
                    return self._decision("local", local_model, f"Policy '{policy_name}' prefers cloud but cloud is disabled/unhealthy.", strategy, policy_name, env, require_approval, None, degraded=True)
                return self._decision("local", local_model, "No healthy provider available.", strategy, policy_name, env, require_approval, None, degraded=True)
            decision = self._decision("cloud", cloud_model, f"Policy '{policy_name}' forces cloud inference.", strategy, policy_name, env, require_approval, local_model)
            return self._apply_price_cap(decision, max_price, local_model, local_available, env, policy_name, require_approval)

        if strategy == "cost_aware":
            if local_available:
                reason = f"Cost-aware policy '{policy_name}' selected zero-marginal-cost local inference."
                if requested and (cloud_exact and not local_exact) and cloud_available:
                    reason = f"Requested cloud model '{requested}' is explicitly named; honouring it under cost-aware policy."
                    cloud_decision = self._decision("cloud", cloud_model, reason, strategy, policy_name, env, require_approval, local_fallback)
                    return self._apply_price_cap(cloud_decision, max_price, local_model, local_available, env, policy_name, require_approval)
                return self._decision("local", local_model, reason, strategy, policy_name, env, require_approval, cloud_fallback)
            if cloud_available:
                cloud_decision = self._decision("cloud", cloud_model, "Local unavailable; cost-aware routing fell back to cloud.", strategy, policy_name, env, require_approval, local_fallback, degraded=True)
                return self._apply_price_cap(cloud_decision, max_price, local_model, local_available, env, policy_name, require_approval)
            return self._decision("local", local_model, "No healthy provider available.", strategy, policy_name, env, require_approval, None, degraded=True)

        # auto (default): local-first, but honour an explicitly known model.
        if requested and local_exact:
            return self._decision("local", local_model, f"Model '{requested}' is available locally (local-first).", "auto", policy_name, env, require_approval, cloud_fallback)

        if requested and cloud_exact and cloud_available:
            decision = self._decision("cloud", cloud_model, f"Model '{requested}' exists only in the cloud catalog.", "auto", policy_name, env, require_approval, local_fallback)
            return self._apply_price_cap(decision, max_price, local_model, local_available, env, policy_name, require_approval)

        if local_available:
            note = ""
            if raw and not local_exact:
                note = f" Unknown model '{requested}' mapped to local default '{local_model}'."
            return self._decision("local", local_model, f"Local-first auto routing selected Ollama.{note}", "auto", policy_name, env, require_approval, cloud_fallback)

        if cloud_available:
            return self._decision("cloud", cloud_model, "Ollama is unreachable; auto routing failed over to cloud.", "auto", policy_name, env, require_approval, None, degraded=True)

        return self._decision("local", local_model, "No healthy provider available; request will fail upstream.", "auto", policy_name, env, require_approval, None, degraded=True)

    # ----------------------------------------------------------------- utils
    def _decision(
        self,
        provider: Provider,
        model: str,
        reason: str,
        strategy: str,
        policy_name: str | None,
        env: RoutingEnvironment,
        require_approval: bool,
        fallback_model: str | None,
        *,
        degraded: bool = False,
    ) -> RouteDecision:
        prices = price_for(model) if provider == "cloud" else {"input": 0.0, "output": 0.0}
        fallback_provider: Provider | None = None
        if provider == "local" and env.cloud_available:
            fallback_provider = "cloud"
        elif provider == "cloud" and env.local_healthy:
            fallback_provider = "local"
        return RouteDecision(
            provider=provider,
            model=model,
            reason=reason,
            strategy=strategy,
            policy_name=policy_name,
            fallback_provider=fallback_provider,
            fallback_model=fallback_model if fallback_provider else None,
            degraded=degraded,
            require_approval=require_approval,
            input_price_per_million=prices["input"],
            output_price_per_million=prices["output"],
        )

    def _apply_price_cap(
        self,
        decision: RouteDecision,
        max_price: float | None,
        local_model: str,
        local_available: bool,
        env: RoutingEnvironment,
        policy_name: str | None,
        require_approval: bool,
    ) -> RouteDecision:
        if max_price is None or decision.provider != "cloud":
            return decision
        if decision.input_price_per_million <= max_price:
            return decision
        if local_available:
            return self._decision(
                "local",
                local_model,
                (
                    f"Cloud price ${decision.input_price_per_million:.2f}/M exceeds policy cap "
                    f"${max_price:.2f}/M; routed locally."
                ),
                "cost_aware",
                policy_name,
                env,
                require_approval,
                self.cloud_default,
                degraded=True,
            )
        decision.reason += f" (warning: price exceeds cap but no local fallback is healthy)"
        decision.degraded = True
        return decision

    def _fallback_if_unhealthy(
        self,
        decision: RouteDecision,
        env: RoutingEnvironment,
        policy: Any,
        require_approval: bool,
    ) -> RouteDecision:
        if decision.provider == "local" and not env.local_healthy and env.cloud_available:
            return self._decision(
                "cloud",
                getattr(policy, "cloud_model", None) or self.cloud_default,
                "Local policy selected but Ollama is unreachable; failed over to cloud.",
                decision.strategy,
                decision.policy_name,
                env,
                require_approval,
                None,
                degraded=True,
            )
        return decision
