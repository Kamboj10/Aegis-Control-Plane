"""Tool execution runner enforcing the RBAC/approval firewall."""

from __future__ import annotations

import logging

from app.admin_agent.tools import (
    TOOLS,
    ToolArgumentError,
    ToolContext,
    validate_arguments,
)
from app.schemas.internal import ToolResult
from app.security.rbac import check_tool_access
from app.services.keys import KeyServiceError

logger = logging.getLogger("aegis.tools")


async def execute_tool(
    context: ToolContext,
    tool_name: str,
    arguments: dict[str, object],
    *,
    bypass_approval: bool = False,
    role: str | None = None,
) -> ToolResult:
    acting_role = role or context.actor.role
    decision = check_tool_access(acting_role, tool_name)
    if not decision.allowed:
        return ToolResult(tool=tool_name, status="denied", error=decision.reason)

    if decision.requires_approval and not bypass_approval:
        return ToolResult(
            tool=tool_name,
            status="pending_approval",
            output={
                "risk_level": decision.risk_level,
                "message": "This tool requires a human-in-the-loop approval ticket.",
            },
        )

    definition = TOOLS.get(tool_name)
    if definition is None:
        return ToolResult(tool=tool_name, status="error", error=f"unknown tool '{tool_name}'")

    try:
        validated = validate_arguments(tool_name, dict(arguments))
        output = await definition.handler(context, validated)
        return ToolResult(tool=tool_name, status="success", output=output)
    except (ToolArgumentError, KeyServiceError, ValueError) as exc:
        return ToolResult(tool=tool_name, status="error", error=str(exc)[:500])
    except Exception as exc:  # pragma: no cover - defensive, still audited by caller
        logger.exception("tool '%s' crashed", tool_name)
        return ToolResult(tool=tool_name, status="error", error=f"{type(exc).__name__}: {str(exc)[:300]}")
