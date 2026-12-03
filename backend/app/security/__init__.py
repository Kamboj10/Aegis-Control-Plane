"""Security primitives: auth, injection guard, PII redaction, RBAC firewall."""

from app.security.auth import (
    authenticate_key,
    ensure_bootstrap_admin,
    generate_api_key,
    get_current_key,
    hash_api_key,
    require_admin,
    require_auditor,
    require_operator,
    require_role,
    role_at_least,
)
from app.security.injection import InjectionFinding, PromptInjectionGuard
from app.security.pii import PIIRedactor, PIIReport
from app.security.rbac import (
    TOOL_POLICIES,
    ToolDecision,
    check_tool_access,
    has_permission,
    tool_catalog,
)

__all__ = [
    "InjectionFinding",
    "PIIRedactor",
    "PIIReport",
    "PromptInjectionGuard",
    "TOOL_POLICIES",
    "ToolDecision",
    "authenticate_key",
    "check_tool_access",
    "ensure_bootstrap_admin",
    "generate_api_key",
    "get_current_key",
    "has_permission",
    "hash_api_key",
    "require_admin",
    "require_auditor",
    "require_operator",
    "require_role",
    "role_at_least",
    "tool_catalog",
]
