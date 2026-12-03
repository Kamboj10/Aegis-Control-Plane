"""Internal API schemas used by the Mission Control dashboard."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models import ROLES


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --------------------------------------------------------------------- keys
class TenantKeyCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    role: Literal["admin", "operator", "auditor", "viewer"] = "operator"
    rpm_limit: int | None = Field(default=None, ge=1, le=100_000)
    daily_budget_usd: float | None = Field(default=None, ge=0.0, le=1_000_000)
    notes: str | None = Field(default=None, max_length=2000)


class TenantKeyUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    role: Literal["admin", "operator", "auditor", "viewer"] | None = None
    is_active: bool | None = None
    rpm_limit: int | None = Field(default=None, ge=1, le=100_000)
    daily_budget_usd: float | None = Field(default=None, ge=0.0, le=1_000_000)
    notes: str | None = Field(default=None, max_length=2000)


class TenantKeyOut(ORMModel):
    id: str
    name: str
    key_prefix: str
    role: str
    is_active: bool
    rpm_limit: int
    daily_budget_usd: float | None
    spent_usd: float
    budget_remaining: float | None = None
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None
    notes: str | None


class TenantKeyCreated(TenantKeyOut):
    api_key: str


# -------------------------------------------------------------------- audit
class AuditOut(ORMModel):
    id: int
    request_id: str
    created_at: datetime
    tenant_key_id: str | None
    tenant_name: str | None
    action: str
    resource: str | None
    status: str
    ip_address: str | None
    provider: str | None
    model: str | None
    prompt_tokens: int
    completion_tokens: int
    cost_usd: float
    latency_ms: float
    risk_score: float
    detail: dict[str, Any]


class AuditPage(BaseModel):
    items: list[AuditOut]
    total: int
    limit: int
    offset: int


# ----------------------------------------------------------------- policies
class PolicyCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str | None = None
    priority: int = Field(default=100, ge=0, le=10_000)
    match_pattern: str = Field(default="*", min_length=1, max_length=160)
    strategy: Literal["local", "cloud", "auto", "cost_aware"] = "auto"
    local_model: str | None = Field(default=None, max_length=160)
    cloud_model: str | None = Field(default=None, max_length=160)
    max_cost_per_million: float | None = Field(default=None, ge=0)
    require_approval: bool = False
    is_active: bool = True


class PolicyUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = None
    priority: int | None = Field(default=None, ge=0, le=10_000)
    match_pattern: str | None = Field(default=None, min_length=1, max_length=160)
    strategy: Literal["local", "cloud", "auto", "cost_aware"] | None = None
    local_model: str | None = Field(default=None, max_length=160)
    cloud_model: str | None = Field(default=None, max_length=160)
    max_cost_per_million: float | None = Field(default=None, ge=0)
    require_approval: bool | None = None
    is_active: bool | None = None


class PolicyOut(ORMModel):
    id: str
    name: str
    description: str | None
    priority: int
    match_pattern: str
    strategy: str
    local_model: str | None
    cloud_model: str | None
    max_cost_per_million: float | None
    require_approval: bool
    is_active: bool
    created_at: datetime
    updated_at: datetime


# ----------------------------------------------------------------- registry
class ModelOut(ORMModel):
    id: str
    provider: str
    name: str
    display_name: str | None
    family: str | None
    parameter_size: str | None
    quantization: str | None
    context_length: int | None
    size_bytes: int | None
    digest: str | None
    capabilities: list[str]
    raw_metadata: dict[str, Any]
    is_active: bool
    last_seen_at: datetime
    first_seen_at: datetime


class KnowledgeOut(ORMModel):
    id: str
    category: str
    key: str
    title: str
    content: str
    source: str
    version: str
    updated_at: datetime


class SyncResult(BaseModel):
    started_at: datetime
    finished_at: datetime
    duration_ms: float
    local_models: int
    cloud_models: int
    knowledge_entries: int
    deactivated: int
    errors: list[str]
    cloud_enabled: bool


# ------------------------------------------------------------------ copilot
class CopilotChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    execute_safe_tools: bool = True
    context: dict[str, Any] | None = None


class PlanStep(BaseModel):
    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    rationale: str | None = None
    requires_approval: bool = False
    risk_level: Literal["low", "medium", "high", "critical"] = "low"


class ToolResult(BaseModel):
    tool: str
    status: Literal["success", "error", "denied", "pending_approval", "planned"]
    output: Any = None
    error: str | None = None


class CopilotChatResponse(BaseModel):
    reply: str
    plan: list[PlanStep]
    tool_results: list[ToolResult]
    tickets: list["TicketOut"]
    provider: str
    model: str
    latency_ms: float


class ToolInfo(BaseModel):
    name: str
    description: str
    permission: str
    requires_approval: bool
    risk_level: str
    parameters: dict[str, Any]


# --------------------------------------------------------------------- HITL
class TicketOut(ORMModel):
    id: str
    created_at: datetime
    expires_at: datetime
    tenant_key_id: str | None
    tenant_name: str | None
    action_type: str
    title: str
    summary: str | None
    risk_level: str
    status: str
    payload: dict[str, Any]
    result: dict[str, Any] | None
    decided_by: str | None
    decided_at: datetime | None
    decision_note: str | None
    error: str | None
    source: str


class TicketDecision(BaseModel):
    note: str | None = Field(default=None, max_length=2000)
    confirm: bool = True

    @field_validator("confirm")
    @classmethod
    def _must_confirm(cls, value: bool) -> bool:
        if not value:
            raise ValueError("confirm must be true to decide a ticket")
        return value


# ---------------------------------------------------------------- dashboard
class ProviderStatus(BaseModel):
    name: str
    healthy: bool
    detail: str | None = None
    latency_ms: float | None = None
    enabled: bool = True
    models: int = 0


class TimePoint(BaseModel):
    bucket: str
    requests: int
    errors: int
    cost_usd: float
    tokens: int


class DashboardOverview(BaseModel):
    generated_at: datetime
    requests_24h: int
    errors_24h: int
    cost_24h_usd: float
    tokens_24h: int
    active_keys: int
    total_keys: int
    pending_approvals: int
    catalog_models: int
    local_requests_24h: int
    cloud_requests_24h: int
    blocked_24h: int
    avg_latency_ms: float
    providers: list[ProviderStatus]
    hardware: dict[str, Any]
    timeseries: list[TimePoint]
    top_models: list[dict[str, Any]]
    recent_audit: list[AuditOut]


class TelemetrySnapshot(BaseModel):
    generated_at: datetime
    hardware: dict[str, Any]
    history: list[dict[str, Any]]
    providers: list[ProviderStatus]
    local_models: list[str]
    cloud_enabled: bool


class HealthResponse(BaseModel):
    status: str
    version: str
    environment: str
    database: bool
    cloud_enabled: bool
    ollama_healthy: bool
    uptime_seconds: float


class MessageResponse(BaseModel):
    ok: bool = True
    message: str


class Pagination(BaseModel):
    total: int
    limit: int
    offset: int


CopilotChatResponse.model_rebuild()
