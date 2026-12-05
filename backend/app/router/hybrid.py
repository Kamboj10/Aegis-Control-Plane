"""Hybrid local/cloud routing engine.

Decision order:

1. Explicit ``local/`` or ``cloud/`` model prefixes are always honoured.
2. The highest-priority active routing policy whose glob matches the requested
   model wins.
3. ``local`` forces Ollama, ``cloud`` forces cloud, ``auto`` and
   ``cost_aware`` provide true hybrid routing: PII/routine prompts stay local,
   complex work escalates to healthy in-budget cloud, and local is the safe
   fallback.
4. Health-aware fallback: cloud failures can fall back to local; a missing
   local model falls back to the first active local catalog model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Any, Literal

from app.services.pricing import price_for

Provider = Literal["local", "cloud"]

DEFAULT_LOCAL_MODEL = "gemma3:1b"
DEFAULT_CLOUD_MODEL = "gpt-4o-mini"
ROUTINE_TOKEN_LIMIT = 120

_COMPLEX_KEYWORDS = (
    # multi-step / reasoning
    "multi-step",
    "multi step",
    "step by step",
    "step-by-step",
    "reason",
    "reasoning",
    "analyze",
    "analyse",
    "analysis",
    "compare",
    "evaluate",
    "tradeoff",
    "trade-off",
    "pros and cons",
    "plan",
    "strategy",
    "investigate",
    # code
    "code",
    "coding",
    "python",
    "typescript",
    "javascript",
    "java",
    "golang",
    "rust",
    "c++",
    "react",
    "fastapi",
    "django",
    "sql",
    "regex",
    "schema",
    "api",
    "bug",
    "debug",
    "refactor",
    "implement",
    "function",
    "class",
    "test",
    "traceback",
    "stack trace",
    "docker",
    "kubernetes",
    # architecture
    "architecture",
    "architect",
    "system design",
    "design",
    "scalability",
    "scalable",
    "distributed",
    "microservice",
    "event-driven",
    "infrastructure",
    "migration",
)

_REDACTED_PII_RE = re.compile(r"\[REDACTED_[A-Z0-9_]+(?:_\d+)?\]", re.IGNORECASE)


@dataclass(frozen=True)
class RoutingEnvironment:
    local_healthy: bool
    cloud_enabled: bool
    cloud_healthy: bool
    local_models: tuple[str, ...] = ()
    cloud_models: tuple[str, ...] = ()
    default_local_model: str = DEFAULT_LOCAL_MODEL
    default_cloud_model: str = DEFAULT_CLOUD_MODEL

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
    route_reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "reason": self.reason,
            "route_reason": self.route_reason or self.reason,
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


def resolve_local_model(candidate: str | None, models: tuple[str, ...] | list[str], fallback: str | None = None) -> str:
    """Resolve a local model against active local catalog entries.

    Never return a configured/requested name that is absent from the active
    local catalog when another active local model exists. The first active
    local model is the safe fallback. Base-name matching supports Ollama tags
    such as ``llama3.1`` versus ``llama3.1:latest``.
    """
    active = [m for m in models if isinstance(m, str) and m.strip()]
    wanted = (candidate or "").strip()
    if not active:
        return wanted or (fallback or "").strip() or DEFAULT_LOCAL_MODEL

    lowered = {m.lower(): m for m in active}
    if wanted.lower() in lowered:
        return lowered[wanted.lower()]
    if wanted:
        base = wanted.lower().split(":", 1)[0]
        for lower, original in lowered.items():
            if lower.split(":", 1)[0] == base:
                return original
    return active[0]


def _policy_candidates(name: str) -> list[str]:
    """Names a policy may match: the raw request plus its prefix-stripped form."""
    candidates = [name]
    _prefix, stripped = _strip_prefix(name)
    if stripped and stripped != name:
        candidates.append(stripped)
    return candidates


def select_policy(requested_model: str | None, policies: list[Any]) -> Any | None:
    """Pick the first active policy by priority, with a ``*`` fallback."""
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


def _has_pii(pii_findings: list[Any] | None, pii_counts: dict[str, int] | None, prompt: str) -> bool:
    if pii_findings:
        return True
    if pii_counts and any(int(v or 0) > 0 for v in pii_counts.values()):
        return True
    return bool(_REDACTED_PII_RE.search(prompt or ""))


def _token_estimate(prompt: str) -> int:
    return max(1, (len(prompt or "") + 3) // 4)


def _is_complex_prompt(prompt: str, prompt_tokens: int | None = None) -> bool:
    text = (prompt or "").lower()
    tokens = prompt_tokens if prompt_tokens is not None else _token_estimate(prompt)
    if tokens >= ROUTINE_TOKEN_LIMIT:
        return True
    if len(text) >= ROUTINE_TOKEN_LIMIT * 4:
        return True
    return any(re.search(r"(?<!\w)" + re.escape(keyword) + r"(?!\w)", text) for keyword in _COMPLEX_KEYWORDS)


class HybridRouter:
    def __init__(self, local_default: str, cloud_default: str) -> None:
        self.local_default = local_default or DEFAULT_LOCAL_MODEL
        self.cloud_default = cloud_default or DEFAULT_CLOUD_MODEL

    def choose(
        self,
        requested_model: str | None,
        policies: list[Any],
        env: RoutingEnvironment,
        *,
        prompt: str | None = None,
        pii_findings: list[Any] | None = None,
        pii_counts: dict[str, int] | None = None,
        cloud_within_budget: bool = True,
        within_daily_budget: bool | None = None,
        prompt_tokens: int | None = None,
    ) -> RouteDecision:
        policy = select_policy(requested_model, policies)
        strategy = _normalize(getattr(policy, "strategy", "auto")) or "auto"
        policy_name = getattr(policy, "name", None)
        max_price = getattr(policy, "max_cost_per_million", None)
        require_approval = bool(getattr(policy, "require_approval", False))

        raw = (requested_model or "").strip()
        raw_normalized = _normalize(raw)
        prefix_provider, unprefixed = _strip_prefix(raw_normalized)
        raw_is_auto = raw_normalized in {"", "auto"}
        requested = "" if raw_is_auto or _normalize(unprefixed) in {"", "auto"} else unprefixed

        local_default = (
            getattr(policy, "local_model", None)
            or env.default_local_model
            or self.local_default
            or DEFAULT_LOCAL_MODEL
        )
        cloud_default = (
            getattr(policy, "cloud_model", None)
            or env.default_cloud_model
            or self.cloud_default
            or DEFAULT_CLOUD_MODEL
        )

        local_requested = requested if prefix_provider != "cloud" else ""
        cloud_requested = requested if prefix_provider != "local" else ""

        local_model, local_exact = _find_model(local_requested, env.local_models, local_default)
        cloud_model, cloud_exact = _find_model(cloud_requested, env.cloud_models, cloud_default)
        local_model = resolve_local_model(local_model, env.local_models, local_default)
        cloud_fallback = cloud_model if cloud_model else cloud_default

        cloud_provider_available = env.cloud_available
        budget_ok = cloud_within_budget and (within_daily_budget if within_daily_budget is not None else True)
        cloud_available = cloud_provider_available and budget_ok
        local_available = env.local_healthy

        # ---------------------------------------------------------- explicit local
        if prefix_provider == "local":
            return self._decision(
                "local",
                local_model,
                "Explicit local/ prefix honoured; local-only routing.",
                "explicit",
                policy_name,
                env,
                require_approval,
                cloud_fallback,
                degraded=not local_available,
                route_reason="local-explicit",
                cloud_fallback=False,
            )

        # ---------------------------------------------------------- explicit cloud
        if prefix_provider == "cloud":
            # Cloud is forced. At dispatch time, a real provider error can fall
            # back to local; disabled/unhealthy cloud is not silently treated as
            # a local-only request.
            decision = self._decision(
                "cloud",
                cloud_model,
                "Explicit cloud/ prefix honoured.",
                "explicit",
                policy_name,
                env,
                require_approval,
                local_model,
                degraded=not cloud_provider_available,
                route_reason="cloud-explicit",
            )
            return decision

        # ---------------------------------------------------------- policy: local
        if strategy == "local":
            return self._decision(
                "local",
                local_model,
                f"Policy '{policy_name}' forces local-only inference.",
                strategy,
                policy_name,
                env,
                require_approval,
                cloud_fallback,
                degraded=not local_available,
                route_reason="local-only",
                cloud_fallback=False,
            )

        # ---------------------------------------------------------- policy: cloud
        if strategy == "cloud":
            if not cloud_available:
                return self._decision(
                    "local",
                    local_model,
                    f"Policy '{policy_name}' prefers cloud but cloud is disabled/unhealthy/over budget.",
                    strategy,
                    policy_name,
                    env,
                    require_approval,
                    None,
                    degraded=True,
                    route_reason="local-fallback",
                    cloud_fallback=False,
                )
            decision = self._decision(
                "cloud",
                cloud_model,
                f"Policy '{policy_name}' forces cloud inference.",
                strategy,
                policy_name,
                env,
                require_approval,
                local_model,
                route_reason="cloud-preferred",
            )
            return self._apply_price_cap(decision, max_price, local_model, local_available, env, policy_name, require_approval)

        # ---------------------------------------------------------- auto / cost_aware
        if strategy in {"auto", "cost_aware"}:
            policy_lower = _normalize(policy_name)
            intelligent = raw_is_auto or not requested or policy_lower in {
                "local-first",
                "local_first",
                "localfirst",
                "hybrid",
                "hybrid_auto",
                "hybrid-auto",
                "auto",
            }
            # Existing catalog behaviour for non-hybrid policies: a
            # non-prefixed explicitly named model remains usable. Explicit
            # cloud/ and local/ prefixes were handled above.
            if requested and not raw_is_auto and not intelligent:
                if local_exact:
                    return self._decision(
                        "local",
                        local_model,
                        f"Model '{requested}' is available locally.",
                        strategy,
                        policy_name,
                        env,
                        require_approval,
                        cloud_fallback,
                    )
                if cloud_exact and cloud_available:
                    decision = self._decision(
                        "cloud",
                        cloud_model,
                        f"Model '{requested}' exists only in the cloud catalog."
                        if strategy == "auto"
                        else f"Requested cloud model '{requested}' is explicitly named; honouring it under cost-aware policy.",
                        strategy,
                        policy_name,
                        env,
                        require_approval,
                        local_model,
                    )
                    return self._apply_price_cap(decision, max_price, local_model, local_available, env, policy_name, require_approval)

            if intelligent:
                prompt_text = prompt if prompt is not None else raw
                has_pii = _has_pii(pii_findings, pii_counts, prompt_text)
                complex_prompt = _is_complex_prompt(prompt_text, prompt_tokens)

                # Private/redacted or routine short work stays local.
                if has_pii or not complex_prompt:
                    return self._decision(
                        "local",
                        local_model,
                        "local-privacy-or-routine",
                        strategy,
                        policy_name,
                        env,
                        require_approval,
                        cloud_fallback,
                        route_reason="local-privacy-or-routine",
                        cloud_fallback=not has_pii and cloud_available,
                    )

                # Complex work escalates only when cloud is healthy and in budget.
                if cloud_available:
                    decision = self._decision(
                        "cloud",
                        cloud_model,
                        "cloud-complex-reasoning",
                        strategy,
                        policy_name,
                        env,
                        require_approval,
                        local_model,
                        route_reason="cloud-complex-reasoning",
                    )
                    return self._apply_price_cap(decision, max_price, local_model, local_available, env, policy_name, require_approval)

                # Cloud disabled, unhealthy, over budget, or price-capped -> local.
                return self._decision(
                    "local",
                    local_model,
                    "local-fallback",
                    strategy,
                    policy_name,
                    env,
                    require_approval,
                    cloud_fallback if cloud_available else None,
                    degraded=True,
                    route_reason="local-fallback",
                    cloud_fallback=False,
                )

        # ---------------------------------------------------------- safe local default
        if local_available:
            note = ""
            if raw and requested and not local_exact and not raw_is_auto:
                note = f" Unknown model '{requested}' mapped to active local '{local_model}'."
            return self._decision(
                "local",
                local_model,
                f"Local-first routing selected Ollama.{note}",
                "auto",
                policy_name,
                env,
                require_approval,
                cloud_fallback,
            )

        if cloud_available:
            return self._decision(
                "cloud",
                cloud_model,
                "Ollama is unreachable; routing failed over to cloud.",
                "auto",
                policy_name,
                env,
                require_approval,
                None,
                degraded=True,
                route_reason="local-fallback",
            )

        return self._decision(
            "local",
            local_model,
            "No healthy provider available; request will fail upstream.",
            "auto",
            policy_name,
            env,
            require_approval,
            None,
            degraded=True,
            route_reason="local-fallback",
        )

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
        route_reason: str | None = None,
        cloud_fallback: bool = True,
    ) -> RouteDecision:
        prices = price_for(model) if provider == "cloud" else {"input": 0.0, "output": 0.0}
        fallback_provider: Provider | None = None
        if provider == "local" and env.cloud_available and cloud_fallback:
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
            route_reason=route_reason,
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
                route_reason="local-fallback",
            )
        decision.reason += " (warning: price exceeds cap but no local fallback is healthy)"
        decision.degraded = True
        return decision
