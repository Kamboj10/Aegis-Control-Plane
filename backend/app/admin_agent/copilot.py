"""AI administrative copilot.

The copilot is a plan/execute agent.  It reads this installation's live
knowledge base, asks the configured LLM for a strict JSON plan made of
registered administrative tools, and then runs the plan through the RBAC tool
firewall.  Read-only tools execute immediately; privileged tools become
human-in-the-loop approval tickets instead of mutating anything.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_agent.hitl import ApprovalEngine, plan_step_from_tool, ticket_out
from app.admin_agent.runner import execute_tool
from app.admin_agent.tools import (
    TOOLS,
    ToolArgumentError,
    ToolContext,
    validate_arguments,
)
from app.config import get_settings
from app.errors import ProviderError
from app.models import KnowledgeEntry, TenantKey
from app.registry.sync import knowledge_as_prompt
from app.schemas.internal import (
    CopilotChatResponse,
    PlanStep,
    TicketOut,
    ToolResult,
)
from app.security.rbac import check_tool_access
from app.services.audit import write_audit
from app.services.pricing import estimate_tokens

MAX_PLAN_STEPS = 5
MAX_CONTEXT_ENTRIES = 6


@dataclass
class CopilotOutcome:
    response: CopilotChatResponse
    raw_reply: str


class CopilotError(Exception):
    def __init__(self, message: str, *, status_code: int = 503) -> None:
        self.status_code = status_code
        super().__init__(message)


# --------------------------------------------------------------------- prompt
def _tool_manifest() -> str:
    lines: list[str] = []
    for tool in TOOLS.values():
        schema = tool.args_model.model_json_schema()
        properties = schema.get("properties") or {}
        required = schema.get("required") or []
        fields: list[str] = []
        for name, spec in properties.items():
            kind = spec.get("type") or spec.get("anyOf") or "value"
            if isinstance(kind, list):
                kind = "|".join(str(item.get("type", "value")) if isinstance(item, dict) else str(item) for item in kind)
            marker = "" if name in required else "?"
            fields.append(f"{name}{marker}:{kind}")
        signature = ", ".join(fields) or "no arguments"
        lines.append(f"- {tool.name}({signature}) :: {tool.description}")
    return "\n".join(lines)


SYSTEM_PROMPT = """You are Aegis Copilot, the AI operations administrator for Aegis-CP,
a local-first AI control plane. You answer with an executable plan, not prose.

RULES
1. Only use tools listed below. Never invent a tool.
2. Read-only tools may execute immediately. Mutating tools create an approval
   ticket for a human administrator; that is expected and safe.
3. Never reveal, guess or request API secrets. Never put a secret in arguments.
4. Prefer the smallest correct plan (1-3 steps). Use at most 5 steps.
5. If the request cannot be served by a tool, return an empty plan and explain
   what the operator should do in the UI.

AVAILABLE TOOLS
{tools}

RESPONSE FORMAT - return a single JSON object, no markdown fences:
{{
  "reply": "one or two sentences telling the operator what you will do",
  "steps": [
    {{"tool": "tool_name", "arguments": {{}}, "rationale": "why this step"}}
  ]
}}
"""


def build_system_prompt() -> str:
    return SYSTEM_PROMPT.format(tools=_tool_manifest())


# ------------------------------------------------------------------- planning
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def extract_plan(text: str) -> tuple[str, list[dict[str, Any]]]:
    """Pull ``{reply, steps}`` out of a possibly chatty model response."""
    candidate = text.strip()
    match = _FENCE.search(candidate)
    if match:
        candidate = match.group(1).strip()
    if not candidate.startswith("{"):
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start == -1 or end <= start:
            return text.strip(), []
        candidate = candidate[start : end + 1]
    try:
        payload = json.loads(candidate)
    except json.JSONDecodeError:
        return text.strip(), []
    if not isinstance(payload, dict):
        return text.strip(), []

    reply = payload.get("reply")
    if not isinstance(reply, str) or not reply.strip():
        reply = text.strip()

    raw_steps = payload.get("steps")
    if not isinstance(raw_steps, list):
        raw_steps = payload.get("plan") if isinstance(payload.get("plan"), list) else []

    steps: list[dict[str, Any]] = []
    for item in raw_steps[:MAX_PLAN_STEPS]:
        if not isinstance(item, dict):
            continue
        tool = item.get("tool") or item.get("name")
        if not isinstance(tool, str) or tool not in TOOLS:
            continue
        arguments = item.get("arguments") or item.get("args") or {}
        if not isinstance(arguments, dict):
            arguments = {}
        rationale = item.get("rationale") or item.get("why")
        steps.append(
            {
                "tool": tool,
                "arguments": arguments,
                "rationale": rationale if isinstance(rationale, str) else None,
            }
        )
    return reply, steps


def heuristic_plan(message: str) -> tuple[str, list[dict[str, Any]]]:
    """Deterministic planner used when no LLM is reachable or parsing fails."""
    text = message.lower().strip()

    def step(tool: str, arguments: dict[str, Any] | None = None, rationale: str = "") -> dict[str, Any]:
        return {"tool": tool, "arguments": arguments or {}, "rationale": rationale}

    if any(word in text for word in ("sync", "refresh registry", "rescan")):
        return (
            "Refreshing the model catalogue and administrative knowledge base now.",
            [step("trigger_registry_sync", rationale="operator asked for a registry refresh")],
        )
    if any(word in text for word in ("purge", "expire")) and "ticket" in text:
        return (
            "Expiring stale approval tickets.",
            [step("purge_expired_tickets", rationale="operator asked to expire tickets")],
        )
    if any(word in text for word in ("audit", "log", "blocked", "denied")):
        return (
            "Pulling the most recent audit-ledger entries.",
            [step("query_audit", {"limit": 10}, "recent activity review")],
        )
    if any(word in text for word in ("tenant", "api key", "keys", "budget")):
        return (
            "Listing tenants with budgets, spend and key prefixes (no secrets).",
            [step("list_tenants", rationale="tenant inventory")],
        )
    if any(word in text for word in ("policy", "routing", "route")):
        return (
            "Listing the active routing policies in priority order.",
            [step("list_policies", rationale="routing review")],
        )
    if "model" in text:
        provider = None
        if "local" in text:
            provider = "local"
        elif "cloud" in text:
            provider = "cloud"
        arguments = {"provider": provider} if provider else {}
        return (
            "Listing catalogued models.",
            [step("list_models", arguments, "model inventory")],
        )
    if any(word in text for word in ("status", "health", "cpu", "memory", "gpu", "provider")):
        return (
            "Collecting live provider, hardware, tenant and approval status.",
            [step("system_status", rationale="operator asked for system health")],
        )
    return (
        "I can inspect status, models, tenants, policies and the audit ledger, or draft an "
        "approval ticket for tenant and routing changes. Ask me for one of those.",
        [],
    )


# --------------------------------------------------------------------- LLM I/O
async def _ask_llm(
    app_state: Any,
    system_prompt: str,
    user_prompt: str,
) -> tuple[str, str, str]:
    """Ask local Ollama first, then the cloud provider. Returns (text, provider, model)."""
    settings = get_settings()
    health = getattr(app_state, "health", None)
    ollama = getattr(app_state, "ollama", None)
    cloud = getattr(app_state, "cloud", None)

    candidates: list[str] = []
    if health is not None:
        await health.ensure_fresh(ollama, cloud)
        if health.local_healthy:
            candidates.append("local")
        if health.cloud_healthy:
            candidates.append("cloud")
        candidates.extend(item for item in ("local", "cloud") if item not in candidates)
    else:
        candidates = ["local", "cloud"]

    errors: list[str] = []
    for provider in candidates:
        if provider == "local" and ollama is None:
            continue
        if provider == "cloud" and (cloud is None or not getattr(cloud, "enabled", False)):
            continue
        payload = {
            "model": settings.ollama_default_model if provider == "local" else settings.cloud_default_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.1,
            "max_tokens": 700,
            "response_format": {"type": "json_object"},
        }
        for attempt in range(2):
            try:
                client = ollama if provider == "local" else cloud
                raw = await client.chat(payload)
                text, _, _ = extract_chat_text(provider, raw)
                if text.strip():
                    return text, provider, payload["model"]
                errors.append(f"{provider}: empty completion")
                break
            except ProviderError as exc:
                errors.append(f"{provider}: {exc.message}")
                if not exc.retryable:
                    break
            except Exception as exc:  # pragma: no cover - defensive
                errors.append(f"{provider}: {type(exc).__name__}")
                break

    raise CopilotError(
        "No inference provider is available for the copilot. "
        + ("; ".join(errors[:3]) if errors else "Configure Ollama or a cloud key.")
    )


def extract_chat_text(provider: str, raw: dict[str, Any]) -> tuple[str, str, int]:
    """Return (text, finish_reason, completion_tokens_estimate)."""
    if provider == "local":
        message = raw.get("message") if isinstance(raw.get("message"), dict) else {}
        content = message.get("content") or ""
        if not isinstance(content, str):
            content = str(content)
        return content, str(raw.get("done_reason") or "stop"), int(raw.get("eval_count") or estimate_tokens(content))
    choices = raw.get("choices") or []
    if choices and isinstance(choices[0], dict):
        message = choices[0].get("message") if isinstance(choices[0].get("message"), dict) else {}
        content = message.get("content") or ""
        if not isinstance(content, str):
            content = str(content)
        return content, str(choices[0].get("finish_reason") or "stop"), estimate_tokens(content)
    return "", "stop", 0


# ------------------------------------------------------------------- execution
def _outcome_summary(results: list[ToolResult], tickets: list[TicketOut]) -> str:
    parts: list[str] = []
    for result in results:
        if result.status == "success":
            parts.append(f"`{result.tool}` completed")
        elif result.status == "pending_approval":
            parts.append(f"`{result.tool}` requires approval")
        elif result.status == "denied":
            parts.append(f"`{result.tool}` denied")
        elif result.status == "error":
            parts.append(f"`{result.tool}` failed: {result.error}")
    if tickets:
        parts.append(f"{len(tickets)} approval ticket(s) created")
    return "; ".join(parts)


class CopilotService:
    def __init__(self, session: AsyncSession, *, app_state: Any | None = None) -> None:
        self.session = session
        self.app_state = app_state

    async def _knowledge(self) -> str:
        rows = (
            await self.session.scalars(
                select(KnowledgeEntry).order_by(KnowledgeEntry.category, KnowledgeEntry.key)
            )
        ).all()
        if not rows:
            return ""
        return knowledge_as_prompt(rows[:MAX_CONTEXT_ENTRIES])

    async def chat(
        self,
        *,
        actor: TenantKey,
        message: str,
        execute_safe_tools: bool = True,
        request: Any | None = None,
        provider_override: tuple[str, str, str] | None = None,
    ) -> CopilotChatResponse:
        started = time.perf_counter()
        knowledge = await self._knowledge()
        user_prompt = (
            f"OPERATOR: {actor.name} (role={actor.role})\n"
            f"INSTALLATION CONTEXT\n{knowledge}\n\n"
            f"REQUEST\n{message}"
        )

        used_llm = False
        provider = "heuristic"
        model = "deterministic-planner"
        reply = ""
        plan: list[PlanStep] = []

        if provider_override is not None:
            text, provider, model = provider_override
            used_llm = True
        elif self.app_state is not None:
            try:
                text, provider, model = await _ask_llm(self.app_state, build_system_prompt(), user_prompt)
                used_llm = True
            except CopilotError:
                used_llm = False

        if used_llm:
            reply, steps = extract_plan(text)
            if not steps and not reply.strip():
                reply, steps = heuristic_plan(message)
            plan = [plan_step_from_tool(**step) for step in steps]
        else:
            reply, steps = heuristic_plan(message)
            plan = [plan_step_from_tool(**step) for step in steps]

        plan = plan[:MAX_PLAN_STEPS]
        results, tickets = await self._execute(actor=actor, plan=plan, execute_safe_tools=execute_safe_tools)

        summary = _outcome_summary(results, tickets)
        if summary:
            reply = f"{reply.rstrip()} {summary}." if reply.strip() else f"{summary}."
        if not reply.strip():
            reply = "No action was required."

        latency = round((time.perf_counter() - started) * 1000, 2)
        await write_audit(
            self.session,
            action="copilot.chat",
            tenant_key_id=actor.id,
            tenant_name=actor.name,
            status="success",
            request=request,
            provider=provider,
            model=model,
            latency_ms=latency,
            detail={
                "message_chars": len(message),
                "plan": [step.model_dump(mode="json") for step in plan],
                "results": [result.model_dump(mode="json") for result in results],
                "tickets": [ticket.id for ticket in tickets],
            },
        )
        await self.session.commit()

        return CopilotChatResponse(
            reply=reply,
            plan=plan,
            tool_results=results,
            tickets=tickets,
            provider=provider,
            model=model,
            latency_ms=latency,
        )

    async def _execute(
        self,
        *,
        actor: TenantKey,
        plan: list[PlanStep],
        execute_safe_tools: bool,
    ) -> tuple[list[ToolResult], list[TicketOut]]:
        context = ToolContext(session=self.session, actor=actor, app_state=self.app_state)
        engine = ApprovalEngine(self.session, app_state=self.app_state)
        results: list[ToolResult] = []
        tickets: list[TicketOut] = []

        for step in plan:
            decision = check_tool_access(actor.role, step.tool)
            if not decision.allowed:
                results.append(ToolResult(tool=step.tool, status="denied", error=decision.reason))
                continue
            try:
                validate_arguments(step.tool, dict(step.arguments))
            except ToolArgumentError as exc:
                results.append(ToolResult(tool=step.tool, status="error", error=str(exc)))
                continue

            if decision.requires_approval:
                try:
                    ticket = await engine.create_ticket(
                        actor=actor,
                        tool=step.tool,
                        arguments=dict(step.arguments),
                        source="copilot",
                        reason=step.rationale,
                    )
                except Exception as exc:  # pragma: no cover - defensive
                    results.append(ToolResult(tool=step.tool, status="error", error=str(exc)[:400]))
                    continue
                tickets.append(ticket_out(ticket, reveal_secrets=False))
                results.append(
                    ToolResult(
                        tool=step.tool,
                        status="pending_approval",
                        output={"ticket_id": ticket.id, "risk_level": ticket.risk_level},
                    )
                )
                continue

            if not execute_safe_tools:
                results.append(ToolResult(tool=step.tool, status="planned", output={"arguments": step.arguments}))
                continue

            result = await execute_tool(context, step.tool, dict(step.arguments), role=actor.role)
            results.append(result)

        return results, tickets
