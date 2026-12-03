"""Human-in-the-loop approval engine."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin_agent.runner import execute_tool
from app.admin_agent.tools import TOOLS, ToolContext, scrub_arguments
from app.config import get_settings
from app.database import utcnow
from app.models import ApprovalTicket, TenantKey
from app.schemas.internal import PlanStep, TicketOut, ToolResult
from app.security.rbac import check_tool_access
from app.security.vault import decrypt_secret, is_encrypted_value
from app.services.audit import write_audit

_DECISION_LOCK = asyncio.Lock()


class TicketError(Exception):
    def __init__(self, message: str, *, status_code: int = 400) -> None:
        self.status_code = status_code
        super().__init__(message)


class TicketNotFound(TicketError):
    def __init__(self, ticket_id: str) -> None:
        super().__init__(f"approval ticket '{ticket_id}' not found", status_code=404)


class TicketConflict(TicketError):
    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=409)


class TicketExpired(TicketError):
    def __init__(self) -> None:
        super().__init__("approval ticket has expired", status_code=410)


def _summary(tool: str, arguments: dict[str, Any]) -> str:
    safe = scrub_arguments(arguments)
    if not safe:
        return f"Execute `{tool}` with no arguments."
    rendered = ", ".join(f"{key}={value}" for key, value in safe.items())
    return f"Execute `{tool}` with {rendered}."


def _title(tool: str, arguments: dict[str, Any]) -> str:
    label = arguments.get("name") or arguments.get("tenant_id") or ""
    definition = TOOLS.get(tool)
    description = definition.description if definition else tool
    return f"{tool}{f' ({label})' if label else ''} — {description}"[:200]


class ApprovalEngine:
    def __init__(self, session: AsyncSession, *, app_state: Any | None = None) -> None:
        self.session = session
        self.app_state = app_state

    async def create_ticket(
        self,
        *,
        actor: TenantKey,
        tool: str,
        arguments: dict[str, Any],
        source: str = "copilot",
        reason: str | None = None,
    ) -> ApprovalTicket:
        decision = check_tool_access(actor.role, tool)
        if not decision.allowed:
            raise TicketConflict(decision.reason)
        cfg = get_settings()
        now = utcnow()
        ticket = ApprovalTicket(
            created_at=now,
            expires_at=now + timedelta(minutes=cfg.hitl_ticket_ttl_minutes),
            tenant_key_id=actor.id,
            tenant_name=actor.name,
            action_type=tool,
            title=_title(tool, arguments),
            summary=(reason + " " if reason else "") + _summary(tool, arguments),
            risk_level=decision.risk_level,
            status="pending",
            payload={"tool": tool, "arguments": arguments},
            source=source,
        )
        self.session.add(ticket)
        await self.session.flush()
        await write_audit(
            self.session,
            action="hitl.ticket_created",
            tenant_key_id=actor.id,
            tenant_name=actor.name,
            resource=ticket.id,
            status="pending",
            detail={"tool": tool, "arguments": scrub_arguments(arguments), "risk": decision.risk_level},
        )
        return ticket

    async def list_tickets(self, *, status: str | None = None, limit: int = 50) -> list[ApprovalTicket]:
        statement = select(ApprovalTicket).order_by(desc(ApprovalTicket.created_at)).limit(min(limit, 200))
        if status:
            statement = statement.where(ApprovalTicket.status == status)
        return list((await self.session.scalars(statement)).all())

    async def get_ticket(self, ticket_id: str) -> ApprovalTicket:
        ticket = await self.session.get(ApprovalTicket, ticket_id)
        if ticket is None:
            raise TicketNotFound(ticket_id)
        return ticket

    async def decide(
        self,
        ticket_id: str,
        *,
        approve: bool,
        actor: TenantKey,
        note: str | None = None,
    ) -> ApprovalTicket:
        async with _DECISION_LOCK:
            ticket = await self.get_ticket(ticket_id)
            if ticket.status != "pending":
                raise TicketConflict(f"ticket is already '{ticket.status}'")
            now = utcnow()
            if ticket.expires_at < now:
                ticket.status = "expired"
                ticket.decided_at = now
                self.session.add(ticket)
                await self.session.flush()
                await write_audit(
                    self.session,
                    action="hitl.expired",
                    tenant_key_id=actor.id,
                    tenant_name=actor.name,
                    resource=ticket.id,
                    status="expired",
                    detail={"tool": ticket.action_type},
                )
                raise TicketExpired()

            ticket.decided_by = f"{actor.name} ({actor.role})"
            ticket.decided_at = now
            ticket.decision_note = note

            if not approve:
                ticket.status = "rejected"
                self.session.add(ticket)
                await self.session.flush()
                await write_audit(
                    self.session,
                    action="hitl.rejected",
                    tenant_key_id=actor.id,
                    tenant_name=actor.name,
                    resource=ticket.id,
                    status="rejected",
                    detail={"tool": ticket.action_type, "note": note},
                )
                return ticket

            tool = str(ticket.payload.get("tool") or "")
            arguments = ticket.payload.get("arguments") or {}
            if not isinstance(arguments, dict):
                ticket.status = "failed"
                ticket.error = "ticket payload is malformed"
                self.session.add(ticket)
                await self.session.flush()
                return ticket

            context = ToolContext(session=self.session, actor=actor, app_state=self.app_state)
            result: ToolResult
            try:
                async with self.session.begin_nested():
                    result = await execute_tool(
                        context,
                        tool,
                        arguments,
                        bypass_approval=True,
                        role=actor.role,
                    )
                if result.status != "success":
                    ticket.status = "failed"
                    ticket.error = result.error or f"tool returned status '{result.status}'"
                else:
                    ticket.status = "approved"
                    ticket.result = result.output if isinstance(result.output, dict) else {"output": result.output}
            except Exception as exc:  # pragma: no cover - defensive
                ticket.status = "failed"
                ticket.error = f"{type(exc).__name__}: {str(exc)[:400]}"

            self.session.add(ticket)
            await self.session.flush()
            await write_audit(
                self.session,
                action="hitl.approved" if ticket.status == "approved" else "hitl.failed",
                tenant_key_id=actor.id,
                tenant_name=actor.name,
                resource=ticket.id,
                status="success" if ticket.status == "approved" else "error",
                detail={
                    "tool": tool,
                    "arguments": scrub_arguments(arguments),
                    "error": ticket.error,
                },
            )
            return ticket

    async def purge_expired(self) -> int:
        now = utcnow()
        rows = (
            await self.session.scalars(
                select(ApprovalTicket).where(
                    ApprovalTicket.status == "pending", ApprovalTicket.expires_at < now
                )
            )
        ).all()
        for row in rows:
            row.status = "expired"
            self.session.add(row)
        await self.session.flush()
        return len(rows)


# ------------------------------------------------------------------ rendering
def decrypt_tree(value: Any) -> Any:
    if isinstance(value, str) and is_encrypted_value(value):
        return decrypt_secret(value)
    if isinstance(value, dict):
        return {key: decrypt_tree(item) for key, item in value.items()}
    if isinstance(value, list):
        return [decrypt_tree(item) for item in value]
    return value


def ticket_out(ticket: ApprovalTicket, *, reveal_secrets: bool) -> TicketOut:
    out = TicketOut.model_validate(ticket)
    if reveal_secrets and ticket.result:
        out.result = decrypt_tree(ticket.result)
    elif out.result:
        out.result = _mask_tree(out.result)
    return out


def _mask_tree(value: Any) -> Any:
    if isinstance(value, str) and is_encrypted_value(value):
        return "[encrypted: administrator approval required]"
    if isinstance(value, dict):
        return {key: _mask_tree(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_mask_tree(item) for item in value]
    return value


def plan_step_from_tool(tool: str, arguments: dict[str, Any], rationale: str | None = None) -> PlanStep:
    decision = check_tool_access("admin", tool)
    return PlanStep(
        tool=tool,
        arguments=arguments,
        rationale=rationale,
        requires_approval=decision.requires_approval,
        risk_level=decision.risk_level,  # type: ignore[arg-type]
    )


def payload_preview(ticket: ApprovalTicket) -> str:
    return json.dumps(scrub_arguments(ticket.payload.get("arguments") or {}), default=str)[:400]
