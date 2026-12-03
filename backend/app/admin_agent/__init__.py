"""Administrative copilot + human-in-the-loop approval engine."""

from app.admin_agent.copilot import CopilotError, CopilotService, build_system_prompt, extract_plan
from app.admin_agent.hitl import (
    ApprovalEngine,
    TicketConflict,
    TicketError,
    TicketExpired,
    TicketNotFound,
    ticket_out,
)
from app.admin_agent.runner import execute_tool
from app.admin_agent.tools import (
    TOOLS,
    ToolArgumentError,
    ToolContext,
    scrub_arguments,
    tool_catalog_payload,
    validate_arguments,
)

__all__ = [
    "ApprovalEngine",
    "CopilotError",
    "CopilotService",
    "TOOLS",
    "TicketConflict",
    "TicketError",
    "TicketExpired",
    "TicketNotFound",
    "ToolArgumentError",
    "ToolContext",
    "build_system_prompt",
    "execute_tool",
    "extract_plan",
    "scrub_arguments",
    "ticket_out",
    "tool_catalog_payload",
    "validate_arguments",
]
