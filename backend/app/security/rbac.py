"""Role-based access control and the administrative tool firewall.

Every privileged copilot tool declares a minimum role, a risk level and whether
execution requires a human-in-the-loop approval ticket.  The firewall is the
single authority consulted by both the copilot planner and the HITL executor.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.models import ROLE_RANK


@dataclass(frozen=True)
class ToolPolicy:
    name: str
    min_role: str
    requires_approval: bool
    risk_level: str
    description: str


TOOL_POLICIES: dict[str, ToolPolicy] = {
    "system_status": ToolPolicy("system_status", "viewer", False, "low", "Read hardware, provider and database health."),
    "list_models": ToolPolicy("list_models", "viewer", False, "low", "List catalogued local and cloud models."),
    "query_audit": ToolPolicy("query_audit", "auditor", False, "low", "Query the audit ledger."),
    "list_tenants": ToolPolicy("list_tenants", "auditor", False, "medium", "List tenant keys without secrets."),
    "list_policies": ToolPolicy("list_policies", "viewer", False, "low", "List routing policies."),
    "create_tenant": ToolPolicy("create_tenant", "admin", True, "high", "Create a tenant API key."),
    "update_tenant": ToolPolicy("update_tenant", "admin", True, "high", "Change tenant role, budget or rate limit."),
    "revoke_tenant": ToolPolicy("revoke_tenant", "admin", True, "critical", "Revoke a tenant key immediately."),
    "rotate_tenant_key": ToolPolicy("rotate_tenant_key", "admin", True, "critical", "Rotate a tenant secret."),
    "set_tenant_budget": ToolPolicy("set_tenant_budget", "admin", True, "high", "Update a tenant spend budget."),
    "create_routing_policy": ToolPolicy("create_routing_policy", "admin", True, "medium", "Create a routing policy."),
    "update_routing_policy": ToolPolicy("update_routing_policy", "admin", True, "medium", "Modify a routing policy."),
    "delete_routing_policy": ToolPolicy("delete_routing_policy", "admin", True, "high", "Delete a routing policy."),
    "trigger_registry_sync": ToolPolicy("trigger_registry_sync", "operator", False, "low", "Refresh the model registry."),
    "purge_expired_tickets": ToolPolicy("purge_expired_tickets", "admin", False, "low", "Expire stale approval tickets."),
}

# HTTP permissions for the dashboard API.
PERMISSIONS: dict[str, str] = {
    "dashboard:read": "viewer",
    "telemetry:read": "viewer",
    "registry:read": "viewer",
    "audit:read": "auditor",
    "keys:read": "auditor",
    "keys:write": "admin",
    "policies:read": "viewer",
    "policies:write": "admin",
    "copilot:use": "operator",
    "hitl:read": "auditor",
    "hitl:decide": "admin",
}


def role_at_least(role: str, minimum: str) -> bool:
    return ROLE_RANK.get(role, 0) >= ROLE_RANK.get(minimum, 999)


def has_permission(role: str, permission: str) -> bool:
    minimum = PERMISSIONS.get(permission)
    if minimum is None:
        return False
    return role_at_least(role, minimum)


@dataclass(frozen=True)
class ToolDecision:
    allowed: bool
    requires_approval: bool
    risk_level: str
    reason: str


def check_tool_access(role: str, tool_name: str) -> ToolDecision:
    policy = TOOL_POLICIES.get(tool_name)
    if policy is None:
        return ToolDecision(False, False, "critical", f"Unknown tool '{tool_name}' is not registered.")
    if not role_at_least(role, policy.min_role):
        return ToolDecision(
            False,
            policy.requires_approval,
            policy.risk_level,
            f"Role '{role}' lacks permission for '{tool_name}' (requires '{policy.min_role}').",
        )
    return ToolDecision(True, policy.requires_approval, policy.risk_level, "allowed")


def tool_catalog() -> list[dict[str, object]]:
    return [
        {
            "name": policy.name,
            "min_role": policy.min_role,
            "requires_approval": policy.requires_approval,
            "risk_level": policy.risk_level,
            "description": policy.description,
        }
        for policy in sorted(TOOL_POLICIES.values(), key=lambda item: item.name)
    ]
