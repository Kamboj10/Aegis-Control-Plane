"""ORM entities and shared enumerations."""

from app.models.entities import (
    ApprovalTicket,
    AuditLog,
    KnowledgeEntry,
    ModelCatalog,
    RoutingPolicy,
    TenantKey,
)

ROLES = ("admin", "operator", "auditor", "viewer")

ROLE_RANK = {"viewer": 10, "auditor": 20, "operator": 30, "admin": 40}

__all__ = [
    "ApprovalTicket",
    "AuditLog",
    "KnowledgeEntry",
    "ModelCatalog",
    "ROLES",
    "ROLE_RANK",
    "RoutingPolicy",
    "TenantKey",
]
