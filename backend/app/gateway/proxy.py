"""OpenAI-compatible gateway: /v1/chat/completions, /v1/models, /v1/embeddings.

Client applications authenticate with their own ``sk-aegis-`` key.  The cloud
master key never leaves this process.
"""

from __future__ import annotations

import asyncio
import copy
import time
from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import AsyncSessionLocal, get_session, utcnow
from app.errors import ProviderError
from app.gateway.providers import (
    new_completion_id,
    normalize_cloud_chat,
    normalize_ollama_chat,
    usage_from_openai,
)
from app.gateway.stream import SSE_DONE, StreamAccumulator, sse, stream_provider
from app.models import ModelCatalog, RoutingPolicy, TenantKey
from app.router import (
    HybridRouter,
    RouteDecision,
    RoutingEnvironment,
    circuit_breaker,
    quota_manager,
    request_fingerprint,
)
from app.schemas.openai import (
    ChatCompletionRequest,
    EmbeddingRequest,
    error_payload,
)
from app.security import PIIRedactor, PromptInjectionGuard, get_current_key, require_role
from app.services import (
    estimate_cost,
    estimate_prompt_tokens,
    estimate_tokens,
    write_audit,
)

router = APIRouter(prefix="/v1", tags=["OpenAI Gateway"])


# --------------------------------------------------------------------- errors
@dataclass
class GatewayRejection(Exception):
    status_code: int
    message: str
    code: str
    detail: dict[str, Any] = field(default_factory=dict)
    retry_after: int | None = None

    def __post_init__(self) -> None:
        super().__init__(self.message)


@dataclass
class GatewayContext:
    tenant: TenantKey
    route: RouteDecision
    payload: dict[str, Any]
    prompt_estimate: int
    max_output_tokens: int
    injection: dict[str, Any]
    pii_counts: dict[str, int]
    risk_score: float
    request_id: str


def _rejection_headers(rejection: GatewayRejection) -> dict[str, str]:
    headers = {"X-Aegis-Request-Id": rejection.detail.get("request_id", "")}
    if rejection.retry_after is not None:
        headers["Retry-After"] = str(rejection.retry_after)
    return headers


async def _audit_rejection(
    session: AsyncSession,
    tenant: TenantKey,
    request: Request,
    action: str,
    rejection: GatewayRejection,
) -> JSONResponse:
    await write_audit(
        session,
        action=action,
        tenant_key_id=tenant.id,
        tenant_name=tenant.name,
        status="blocked",
        request=request,
        risk_score=float(rejection.detail.get("risk_score", 0.0) or 0.0),
        detail={"code": rejection.code, **{k: v for k, v in rejection.detail.items() if k != "request_id"}},
        request_id=rejection.detail.get("request_id"),
    )
    return JSONResponse(
        status_code=rejection.status_code,
        content=error_payload(rejection.message, code=rejection.code),
        headers=_rejection_headers(rejection),
    )


# ------------------------------------------------------------------ preflight
async def _routing_environment(session: AsyncSession, request: Request) -> tuple[RoutingEnvironment, list[Any]]:
    cfg = get_settings()
    health = request.app.state.health
    await health.ensure_fresh(request.app.state.ollama, request.app.state.cloud)

    model_rows = (
        await session.scalars(select(ModelCatalog).where(ModelCatalog.is_active.is_(True)))
    ).all()
    local_models = {row.name for row in model_rows if row.provider == "local"}
    cloud_models = {row.name for row in model_rows if row.provider == "cloud"}

    policies = list(
        (await session.scalars(select(RoutingPolicy).where(RoutingPolicy.is_active.is_(True)))).all()
    )
    env = RoutingEnvironment(
        local_healthy=health.local_healthy,
        cloud_enabled=cfg.cloud_enabled,
        cloud_healthy=health.cloud_healthy,
        local_models=tuple(sorted(local_models)),
        cloud_models=tuple(sorted(cloud_models)),
        default_local_model=cfg.ollama_default_model,
        default_cloud_model=cfg.cloud_default_model,
    )
    return env, policies


def _flatten_message_text(messages: list[Any]) -> str:
    """Flatten OpenAI message content (including multimodal text parts) for routing."""
    chunks: list[str] = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if isinstance(content, str):
            chunks.append(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    chunks.append(part["text"])
    return "\n".join(chunks)


def _cloud_within_daily_budget(tenant: TenantKey, estimated_cost_usd: float = 0.0) -> bool:
    """Whether cloud is allowed by the daily FinOps budget before routing."""
    cap = tenant.daily_budget_usd
    if cap is None:
        return True
    spent = float(tenant.spent_usd or 0.0)
    reset_at = tenant.spend_reset_at
    if reset_at is not None and reset_at.date() < utcnow().date():
        spent = 0.0
    cap_value = float(cap)
    if cap_value <= 0.0:
        return False
    return spent < cap_value and spent + max(0.0, float(estimated_cost_usd or 0.0)) <= cap_value + 1e-9


def _success_headers(
    context: GatewayContext,
    *,
    provider: str,
    model: str,
    cost_usd: float,
    degraded: bool,
    remaining_rpm: int,
    remaining_budget: float | None,
) -> dict[str, str]:
    headers = {
        "X-Aegis-Request-Id": context.request_id,
        "X-Aegis-Provider": provider,
        "X-Aegis-Model": _header_safe(model),
        "X-Aegis-Degraded": "true" if degraded else "false",
        "X-Aegis-Risk-Score": f"{context.risk_score:.2f}",
        "X-Aegis-Cost-USD": f"{cost_usd:.8f}",
        "X-Aegis-Policy": _header_safe(context.route.policy_name or "default"),
        "X-Aegis-Route-Reason": _header_safe(context.route.route_reason or context.route.reason),
        "X-RateLimit-Limit": str(context.tenant.rpm_limit),
        "X-RateLimit-Remaining": str(max(0, remaining_rpm)),
    }
    if remaining_budget is not None:
        headers["X-Aegis-Budget-Remaining"] = f"{remaining_budget:.4f}"
    return headers


def _header_safe(value: str) -> str:
    return value.encode("ascii", errors="ignore").decode("ascii") or "unknown"


async def _prepare(
    session: AsyncSession,
    request: Request,
    payload: ChatCompletionRequest,
    action: str = "chat.completions",
) -> GatewayContext:
    cfg = get_settings()
    request_id = request.state.request_id

    if len(payload.messages) > cfg.max_messages_per_request:
        raise GatewayRejection(
            400,
            f"Too many messages: {len(payload.messages)} > {cfg.max_messages_per_request}.",
            "too_many_messages",
            {"request_id": request_id},
        )

    guard = PromptInjectionGuard()
    finding = guard.inspect_messages(payload.messages)
    if finding.blocked:
        raise GatewayRejection(
            400,
            "Request blocked by the prompt-injection firewall.",
            "prompt_injection_blocked",
            {
                "request_id": request_id,
                "risk_score": finding.score,
                "injection": {"score": finding.score, "rules": [m["rule"] for m in finding.matches]},
            },
        )

    redactor = PIIRedactor()
    redacted_messages, pii = redactor.redact_message_payload(payload.messages)
    if pii.blocked:
        raise GatewayRejection(
            400,
            "Request blocked: personally identifiable information detected and PII action is 'block'.",
            "pii_blocked",
            {
                "request_id": request_id,
                "risk_score": min(1.0, 0.5 + pii.total * 0.05),
                "pii": pii.counts,
            },
        )

    if not redacted_messages:
        raise GatewayRejection(400, "Request contains no messages.", "empty_messages", {"request_id": request_id})

    prompt_estimate = estimate_prompt_tokens(redacted_messages)
    if prompt_estimate > cfg.max_request_tokens:
        raise GatewayRejection(
            400,
            f"Prompt exceeds the {cfg.max_request_tokens} token request limit (estimated {prompt_estimate}).",
            "context_length_exceeded",
            {"request_id": request_id, "prompt_tokens": prompt_estimate},
        )

    max_output = min(
        payload.effective_max_tokens or cfg.max_response_tokens,
        cfg.max_response_tokens,
    )

    env, policies = await _routing_environment(session, request)
    hybrid = HybridRouter(cfg.ollama_default_model, cfg.cloud_default_model)
    prompt_text = _flatten_message_text(redacted_messages)
    requested_model = (payload.model or "").strip()
    requested_lower = requested_model.lower()
    explicit_cloud = requested_lower.startswith("cloud/") or requested_lower.startswith("openai/")
    cloud_within_budget = _cloud_within_daily_budget(request.state.tenant)

    route = hybrid.choose(
        payload.model,
        policies,
        env,
        prompt=prompt_text,
        pii_findings=pii.findings,
        pii_counts=pii.counts,
        cloud_within_budget=cloud_within_budget,
        prompt_tokens=prompt_estimate,
    )

    # Conservative cloud estimate can still exceed daily budget. For hybrid
    # routes, re-evaluate once with cloud disabled and stay local. Explicit
    # cloud/ overrides remain cloud and are checked by FinOps quota below.
    estimated_cost = (
        (prompt_estimate / 1_000_000) * route.input_price_per_million
        + (max_output / 1_000_000) * route.output_price_per_million
    )
    if (
        route.provider == "cloud"
        and not explicit_cloud
        and not _cloud_within_daily_budget(request.state.tenant, estimated_cost)
    ):
        route = hybrid.choose(
            payload.model,
            policies,
            env,
            prompt=prompt_text,
            pii_findings=pii.findings,
            pii_counts=pii.counts,
            cloud_within_budget=False,
            prompt_tokens=prompt_estimate,
        )
        route.require_approval = False
        estimated_cost = 0.0

    fingerprint = request_fingerprint(payload.messages, route.model)
    decision = circuit_breaker.check(request.state.tenant.id, fingerprint)
    if not decision.allowed:
        raise GatewayRejection(
            429,
            decision.reason,
            decision.code or "circuit_open",
            {
                "request_id": request_id,
                "circuit": decision.as_dict(),
                "risk_score": 0.4,
            },
            retry_after=decision.retry_after_seconds or 30,
        )

    quota = await quota_manager.check(session, request.state.tenant, estimated_cost_usd=estimated_cost)
    if not quota.allowed:
        raise GatewayRejection(
            429,
            quota.reason,
            quota.code or "rate_limit_exceeded",
            {
                "request_id": request_id,
                "quota": quota.as_dict(),
                "risk_score": 0.0,
            },
            retry_after=quota.retry_after_seconds or 30,
        )

    if route.provider == "cloud" and route.require_approval:
        raise GatewayRejection(
            403,
            f"Routing policy '{route.policy_name}' requires human approval before cloud execution.",
            "hitl_required",
            {"request_id": request_id, "route": route.as_dict(), "risk_score": 0.3},
        )

    provider_payload = payload.model_dump(exclude_none=True)
    provider_payload["messages"] = redacted_messages
    provider_payload["model"] = route.model
    provider_payload["max_tokens"] = max_output
    provider_payload.pop("max_completion_tokens", None)
    provider_payload.pop("metadata", None)
    provider_payload["stream"] = False
    if route.provider == "local":
        provider_payload["n"] = 1

    risk_score = min(1.0, finding.score + min(0.4, pii.total * 0.05))

    return GatewayContext(
        tenant=request.state.tenant,
        route=route,
        payload=provider_payload,
        prompt_estimate=prompt_estimate,
        max_output_tokens=max_output,
        injection={"score": finding.score, "action": finding.action, "rules": [m["rule"] for m in finding.matches]},
        pii_counts=pii.counts,
        risk_score=risk_score,
        request_id=request_id,
    )


# ------------------------------------------------------------------- dispatch
async def _dispatch(
    request: Request,
    provider: str,
    model: str,
    payload: dict[str, Any],
    prompt_estimate: int,
    completion_id: str,
) -> dict[str, Any]:
    if provider == "local":
        raw = await request.app.state.ollama.chat(payload)
        return normalize_ollama_chat(raw, model, completion_id)
    raw = await request.app.state.cloud.chat(payload)
    return normalize_cloud_chat(raw, model, completion_id, prompt_estimate)


async def _dispatch_with_fallback(
    request: Request,
    context: GatewayContext,
    completion_id: str,
) -> tuple[dict[str, Any], str, str, dict[str, Any] | None]:
    route = context.route
    payload = dict(context.payload)
    try:
        data = await _dispatch(
            request, route.provider, route.model, payload, context.prompt_estimate, completion_id
        )
        return data, route.provider, route.model, None
    except ProviderError as primary_error:
        circuit_breaker.record_failure(context.tenant.id, primary_error.message)
        if route.fallback_provider is None or route.fallback_model is None:
            raise
        fallback_payload = dict(payload)
        fallback_payload["model"] = route.fallback_model
        fallback_payload["stream"] = False
        try:
            data = await _dispatch(
                request,
                route.fallback_provider,
                route.fallback_model,
                fallback_payload,
                context.prompt_estimate,
                completion_id,
            )
        except ProviderError:
            raise primary_error
        return data, route.fallback_provider, route.fallback_model, {
            "from_provider": route.provider,
            "from_model": route.model,
            "reason": primary_error.message,
        }


def _screen_output(data: Any) -> Any:
    """Output screening for non-streaming completions.

    Redacts PII from completion text and replaces injection-echo content with a
    safe placeholder. Returns a new object; never mutates provider output.
    """
    if not isinstance(data, dict):
        return data
    screened = copy.deepcopy(data)
    choices = screened.get("choices")
    if isinstance(choices, list):
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            message = choice.get("message")
            if isinstance(message, dict) and isinstance(message.get("content"), str):
                message["content"] = _safe_output_text(message["content"])
    return screened


def _safe_output_text(text: str) -> str:
    redacted = PIIRedactor().redact(text)
    finding = PromptInjectionGuard().inspect(redacted)
    if finding.blocked:
        return "[content removed by output injection firewall]"
    return redacted


def _detail(context: GatewayContext, *, stream: bool, fallback: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "route": context.route.as_dict(),
        "injection": context.injection,
        "pii": context.pii_counts,
        "request": {
            "messages": len(context.payload.get("messages", [])),
            "max_tokens": context.max_output_tokens,
            "stream": stream,
        },
        "fallback": fallback,
    }


# ------------------------------------------------------------ chat endpoint
@router.post("/chat/completions")
async def chat_completions(
    request: Request,
    payload: ChatCompletionRequest,
    tenant: TenantKey = Depends(require_role("operator")),
    session: AsyncSession = Depends(get_session),
):
    try:
        context = await _prepare(session, request, payload)
    except GatewayRejection as rejection:
        return await _audit_rejection(session, tenant, request, "chat.completions", rejection)

    completion_id = new_completion_id()
    started = time.perf_counter()

    if payload.stream:
        return await _stream_completion(request, context, completion_id, started)

    try:
        data, provider_used, model_used, fallback = await _dispatch_with_fallback(request, context, completion_id)
        data = _screen_output(data)
    except ProviderError as exc:
        latency = (time.perf_counter() - started) * 1000
        await write_audit(
            session,
            action="chat.completions",
            tenant_key_id=tenant.id,
            tenant_name=tenant.name,
            resource=context.route.model,
            status="error",
            request=request,
            provider=context.route.provider,
            model=context.route.model,
            prompt_tokens=context.prompt_estimate,
            cost_usd=0.0,
            latency_ms=latency,
            risk_score=context.risk_score,
            detail={**_detail(context, stream=False, fallback=None), "error": exc.message},
            request_id=context.request_id,
        )
        return JSONResponse(
            status_code=502,
            content=error_payload(
                "All inference providers failed for this request. Check provider health in Mission Control.",
                code="upstream_error",
            ),
            headers={"X-Aegis-Request-Id": context.request_id},
        )

    latency = (time.perf_counter() - started) * 1000
    prompt_tokens, completion_tokens = usage_from_openai(data)
    if prompt_tokens == 0:
        prompt_tokens = context.prompt_estimate
    if completion_tokens == 0:
        try:
            completion_tokens = estimate_tokens(str(data["choices"][0]["message"].get("content") or ""))
        except (KeyError, IndexError, TypeError):
            completion_tokens = 0
        if "usage" in data and isinstance(data["usage"], dict):
            data["usage"]["completion_tokens"] = completion_tokens
            data["usage"]["total_tokens"] = prompt_tokens + completion_tokens

    cost = estimate_cost(provider_used, model_used, prompt_tokens, completion_tokens)
    await quota_manager.record_usage(
        session,
        tenant,
        cost_usd=cost,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
    )
    circuit_breaker.record_success(tenant.id)
    await write_audit(
        session,
        action="chat.completions",
        tenant_key_id=tenant.id,
        tenant_name=tenant.name,
        resource=model_used,
        status="success",
        request=request,
        provider=provider_used,
        model=model_used,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cost_usd=cost,
        latency_ms=latency,
        risk_score=context.risk_score,
        detail=_detail(context, stream=False, fallback=fallback),
        request_id=context.request_id,
    )
    headers = _success_headers(
        context,
        provider=provider_used,
        model=model_used,
        cost_usd=cost,
        degraded=bool(fallback) or context.route.degraded,
        remaining_rpm=max(0, tenant.rpm_limit - quota_manager.snapshot().get(tenant.id, 0)),
        remaining_budget=tenant.budget_remaining,
    )
    return JSONResponse(content=data, headers=headers)


async def _stream_failure(request: Request, context: GatewayContext, exc: ProviderError) -> JSONResponse:
    async with AsyncSessionLocal() as session:
        await write_audit(
            session,
            action="chat.completions",
            tenant_key_id=context.tenant.id,
            tenant_name=context.tenant.name,
            status="error",
            request=request,
            provider=context.route.provider,
            model=context.route.model,
            prompt_tokens=context.prompt_estimate,
            risk_score=context.risk_score,
            detail={**_detail(context, stream=True, fallback=None), "error": exc.message},
            request_id=context.request_id,
        )
        await session.commit()
    return JSONResponse(
        status_code=502,
        content=error_payload("No inference provider is currently available.", code="upstream_error"),
        headers={"X-Aegis-Request-Id": context.request_id},
    )


async def _stream_completion(
    request: Request,
    context: GatewayContext,
    completion_id: str,
    started: float,
) -> StreamingResponse | JSONResponse:
    async def build_generator(provider: str, model: str) -> tuple[Any, StreamAccumulator, str]:
        source = (
            request.app.state.ollama.stream_chat({**context.payload, "model": model})
            if provider == "local"
            else request.app.state.cloud.stream_chat({**context.payload, "model": model})
        )
        accumulator = StreamAccumulator()
        generator = stream_provider(
            provider,
            source,
            model=model,
            completion_id=completion_id,
            prompt_estimate=context.prompt_estimate,
            acc=accumulator,
        )
        first_frame = await anext(generator)
        return generator, accumulator, first_frame

    provider_used = context.route.provider
    model_used = context.route.model
    fallback: dict[str, Any] | None = None
    try:
        generator, accumulator, first_frame = await build_generator(provider_used, model_used)
    except ProviderError as primary_error:
        circuit_breaker.record_failure(context.tenant.id, primary_error.message)
        if context.route.fallback_provider and context.route.fallback_model:
            try:
                provider_used = context.route.fallback_provider
                model_used = context.route.fallback_model
                generator, accumulator, first_frame = await build_generator(provider_used, model_used)
                fallback = {
                    "from_provider": context.route.provider,
                    "from_model": context.route.model,
                    "reason": primary_error.message,
                }
            except ProviderError as exc:
                return await _stream_failure(request, context, exc)
        else:
            return await _stream_failure(request, context, primary_error)

    async def finalize(status: str, error: str | None) -> None:
        accumulated_prompt = accumulator.prompt_tokens or context.prompt_estimate
        accumulated_completion = accumulator.completion_tokens or estimate_tokens(accumulator.content)
        cost = estimate_cost(provider_used, model_used, accumulated_prompt, accumulated_completion)
        latency = (time.perf_counter() - started) * 1000
        async with AsyncSessionLocal() as final_session:
            fresh_tenant = await final_session.get(TenantKey, context.tenant.id)
            if fresh_tenant is not None:
                await quota_manager.record_usage(
                    final_session,
                    fresh_tenant,
                    cost_usd=cost,
                    prompt_tokens=accumulated_prompt,
                    completion_tokens=accumulated_completion,
                )
            await write_audit(
                final_session,
                action="chat.completions",
                tenant_key_id=context.tenant.id,
                tenant_name=context.tenant.name,
                resource=model_used,
                status=status,
                request=request,
                provider=provider_used,
                model=model_used,
                prompt_tokens=accumulated_prompt,
                completion_tokens=accumulated_completion,
                cost_usd=cost,
                latency_ms=latency,
                risk_score=context.risk_score,
                detail={
                    **_detail(context, stream=True, fallback=fallback),
                    "error": error,
                    "finish_reason": accumulator.finish_reason,
                },
                request_id=context.request_id,
            )
            await final_session.commit()

    async def body():
        status = "success"
        error: str | None = accumulator.error
        try:
            yield first_frame
            async for frame in generator:
                yield frame
            if accumulator.error:
                status = "error"
                error = accumulator.error
        except ProviderError as exc:
            status = "error"
            error = exc.message
            # Safe streaming error envelope: never forward raw upstream
            # provider bodies to the client.
            yield sse(
                {
                    "error": {
                        "message": "upstream provider error",
                        "type": "upstream_error",
                        "code": exc.provider or "upstream_error",
                    }
                }
            )
            yield SSE_DONE
        except asyncio.CancelledError:
            status = "cancelled"
            error = "client disconnected"
            raise
        finally:
            await asyncio.shield(finalize(status, error))

    headers = _success_headers(
        context,
        provider=provider_used,
        model=model_used,
        cost_usd=0.0,
        degraded=bool(fallback) or context.route.degraded or provider_used != context.route.provider,
        remaining_rpm=max(0, context.tenant.rpm_limit - quota_manager.snapshot().get(context.tenant.id, 0)),
        remaining_budget=context.tenant.budget_remaining,
    )
    headers.update({"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"})
    return StreamingResponse(body(), media_type="text/event-stream", headers=headers)


# ------------------------------------------------------------- models lookup
def _catalogue_defaults() -> list[dict[str, str]]:
    cfg = get_settings()
    entries = [{"provider": "local", "name": cfg.ollama_default_model, "owner": "local"}]
    if cfg.cloud_enabled:
        entries.append({"provider": "cloud", "name": cfg.cloud_default_model, "owner": "cloud"})
    return entries


@router.get("/models")
async def list_models(
    tenant: TenantKey = Depends(require_role("viewer")),
    session: AsyncSession = Depends(get_session),
):
    rows = (await session.scalars(select(ModelCatalog).where(ModelCatalog.is_active.is_(True)))).all()
    entries: list[dict[str, str]] = [
        {"provider": row.provider, "name": row.name, "owner": row.provider} for row in rows
    ]
    if not entries:
        entries = _catalogue_defaults()

    created = int(time.time())
    data: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in entries:
        for model_id in (entry["name"], f"{entry['provider']}/{entry['name']}"):
            if model_id in seen:
                continue
            seen.add(model_id)
            data.append(
                {
                    "id": model_id,
                    "object": "model",
                    "created": created,
                    "owned_by": entry["owner"],
                }
            )
    return {"object": "list", "data": sorted(data, key=lambda item: item["id"])}


@router.get("/models/{model_id:path}")
async def get_model(
    model_id: str,
    tenant: TenantKey = Depends(require_role("viewer")),
    session: AsyncSession = Depends(get_session),
):
    provider, _, name = model_id.partition("/") if "/" in model_id else ("", "", model_id)
    if provider not in {"local", "cloud"}:
        name = model_id
        provider = ""
    statement = select(ModelCatalog).where(ModelCatalog.name == name, ModelCatalog.is_active.is_(True))
    if provider:
        statement = statement.where(ModelCatalog.provider == provider)
    row = await session.scalar(statement)
    if row is None:
        return JSONResponse(status_code=404, content=error_payload(f"Model '{model_id}' not found.", code="model_not_found"))
    return {
        "id": model_id,
        "object": "model",
        "created": int(row.first_seen_at.timestamp()),
        "owned_by": row.provider,
    }


# -------------------------------------------------------------- embeddings
@router.post("/embeddings")
async def embeddings(
    request: Request,
    payload: EmbeddingRequest,
    tenant: TenantKey = Depends(require_role("operator")),
    session: AsyncSession = Depends(get_session),
):
    cfg = get_settings()
    inputs = [payload.input] if isinstance(payload.input, str) else list(payload.input)
    if not inputs:
        return JSONResponse(status_code=400, content=error_payload("input must not be empty.", code="invalid_input"))

    guard = PromptInjectionGuard()
    finding = guard.inspect("\n".join(inputs))
    if finding.blocked:
        rejection = GatewayRejection(
            400,
            "Embedding request blocked by the prompt-injection firewall.",
            "prompt_injection_blocked",
            {"request_id": request.state.request_id, "risk_score": finding.score},
        )
        return await _audit_rejection(session, tenant, request, "embeddings", rejection)

    redactor = PIIRedactor()
    redacted: list[str] = []
    pii_total = 0
    for text in inputs:
        report = redactor.inspect(text)
        if report.blocked:
            rejection = GatewayRejection(
                400,
                "Embedding request blocked: PII detected and PII action is 'block'.",
                "pii_blocked",
                {"request_id": request.state.request_id, "risk_score": 0.5, "pii": report.counts},
            )
            return await _audit_rejection(session, tenant, request, "embeddings", rejection)
        pii_total += report.total
        redacted.append(report.redacted_text)

    route_env, policies = await _routing_environment(session, request)
    hybrid = HybridRouter(cfg.ollama_default_model, cfg.cloud_default_model)
    route = hybrid.choose(payload.model or cfg.ollama_default_model, policies, route_env)
    prompt_estimate = sum(estimate_tokens(text) for text in redacted) or 1
    estimated_cost = (prompt_estimate / 1_000_000) * route.input_price_per_million
    quota = await quota_manager.check(session, tenant, estimated_cost_usd=estimated_cost)
    if not quota.allowed:
        rejection = GatewayRejection(
            429,
            quota.reason,
            quota.code or "rate_limit_exceeded",
            {"request_id": request.state.request_id, "quota": quota.as_dict()},
            retry_after=quota.retry_after_seconds or 30,
        )
        return await _audit_rejection(session, tenant, request, "embeddings", rejection)

    started = time.perf_counter()
    provider_used = route.provider
    model_used = route.model
    fallback = None
    try:
        if route.provider == "local":
            raw = await request.app.state.ollama.embed(route.model, redacted)
            vectors = raw.get("embeddings") or []
            prompt_tokens = int(raw.get("prompt_eval_count") or prompt_estimate)
        else:
            cloud_payload = payload.model_dump(exclude_none=True)
            cloud_payload["input"] = redacted
            cloud_payload["model"] = route.model
            raw = await request.app.state.cloud.embed(cloud_payload)
            vectors = [item.get("embedding", []) for item in raw.get("data", []) if isinstance(item, dict)]
            prompt_tokens = int((raw.get("usage") or {}).get("prompt_tokens") or prompt_estimate)
    except ProviderError as primary_error:
        circuit_breaker.record_failure(tenant.id, primary_error.message)
        if route.fallback_provider is None or route.fallback_model is None:
            await write_audit(
                session,
                action="embeddings",
                tenant_key_id=tenant.id,
                tenant_name=tenant.name,
                status="error",
                request=request,
                provider=route.provider,
                model=route.model,
                prompt_tokens=prompt_estimate,
                risk_score=min(1.0, finding.score + pii_total * 0.05),
                detail={"error": primary_error.message, "route": route.as_dict()},
                request_id=request.state.request_id,
            )
            return JSONResponse(status_code=502, content=error_payload("Embedding provider unavailable.", code="upstream_error"))
        try:
            provider_used = route.fallback_provider
            model_used = route.fallback_model
            if provider_used == "local":
                raw = await request.app.state.ollama.embed(model_used, redacted)
                vectors = raw.get("embeddings") or []
                prompt_tokens = int(raw.get("prompt_eval_count") or prompt_estimate)
            else:
                cloud_payload = payload.model_dump(exclude_none=True)
                cloud_payload["input"] = redacted
                cloud_payload["model"] = model_used
                raw = await request.app.state.cloud.embed(cloud_payload)
                vectors = [item.get("embedding", []) for item in raw.get("data", []) if isinstance(item, dict)]
                prompt_tokens = int((raw.get("usage") or {}).get("prompt_tokens") or prompt_estimate)
            fallback = {"from_provider": route.provider, "from_model": route.model, "reason": primary_error.message}
        except ProviderError as exc:
            await write_audit(
                session,
                action="embeddings",
                tenant_key_id=tenant.id,
                tenant_name=tenant.name,
                status="error",
                request=request,
                provider=route.provider,
                model=route.model,
                prompt_tokens=prompt_estimate,
                risk_score=min(1.0, finding.score + pii_total * 0.05),
                detail={"error": exc.message, "route": route.as_dict()},
                request_id=request.state.request_id,
            )
            return JSONResponse(status_code=502, content=error_payload("Embedding provider unavailable.", code="upstream_error"))

    latency = (time.perf_counter() - started) * 1000
    cost = estimate_cost(provider_used, model_used, prompt_tokens, 0)
    await quota_manager.record_usage(session, tenant, cost_usd=cost, prompt_tokens=prompt_tokens, completion_tokens=0)
    circuit_breaker.record_success(tenant.id)
    await write_audit(
        session,
        action="embeddings",
        tenant_key_id=tenant.id,
        tenant_name=tenant.name,
        resource=model_used,
        status="success",
        request=request,
        provider=provider_used,
        model=model_used,
        prompt_tokens=prompt_tokens,
        cost_usd=cost,
        latency_ms=latency,
        risk_score=min(1.0, finding.score + pii_total * 0.05),
        detail={"route": route.as_dict(), "pii": pii_total, "inputs": len(redacted), "fallback": fallback},
        request_id=request.state.request_id,
    )
    response = {
        "object": "list",
        "data": [
            {"object": "embedding", "index": index, "embedding": vector}
            for index, vector in enumerate(vectors)
        ],
        "model": model_used,
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": 0, "total_tokens": prompt_tokens},
    }
    context = GatewayContext(
        tenant=tenant,
        route=route,
        payload={"messages": []},
        prompt_estimate=prompt_estimate,
        max_output_tokens=0,
        injection={"score": finding.score, "action": finding.action, "rules": []},
        pii_counts={},
        risk_score=min(1.0, finding.score + pii_total * 0.05),
        request_id=request.state.request_id,
    )
    headers = _success_headers(
        context,
        provider=provider_used,
        model=model_used,
        cost_usd=cost,
        degraded=bool(fallback),
        remaining_rpm=max(0, tenant.rpm_limit - quota_manager.snapshot().get(tenant.id, 0)),
        remaining_budget=tenant.budget_remaining,
    )
    return JSONResponse(content=response, headers=headers)






