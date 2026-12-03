"""Administrative knowledge base seeded at boot.

The copilot planner receives this context so it reasons about *this*
installation (providers, limits, security posture) rather than generic advice.
"""

from __future__ import annotations

import hashlib
from typing import Any

from app.config import Settings


def _entry(category: str, key: str, title: str, content: str, source: str = "aegis-core") -> dict[str, Any]:
    checksum = hashlib.sha256(content.encode("utf-8")).hexdigest()
    return {
        "category": category,
        "key": key,
        "title": title,
        "content": content.strip(),
        "source": source,
        "checksum": checksum,
    }


def build_knowledge(settings: Settings) -> list[dict[str, Any]]:
    cloud_state = "enabled" if settings.cloud_enabled else "disabled (no CLOUD_API_KEY)"
    entries = [
        _entry(
            "system",
            "overview",
            "Aegis-CP system overview",
            f"""
Aegis-CP is a local-first AI control plane. Version {settings.app_version}, environment {settings.environment}.
Local inference uses Ollama at {settings.ollama_base_url} (default model {settings.ollama_default_model}).
Cloud proxying is {cloud_state}; when enabled the target is {settings.cloud_base_url} with default model {settings.cloud_default_model}.
All client traffic authenticates with tenant keys (sk-aegis-...). The cloud master key is held only by the backend and is never returned to clients.
Every request passes through: API-key auth -> prompt-injection guard -> PII redaction -> loop circuit breaker -> FinOps quota -> hybrid routing -> audit ledger.
            """,
        ),
        _entry(
            "routing",
            "hybrid-routing",
            "Hybrid local/cloud routing semantics",
            """
Routing rules, evaluated in order:
1. A model prefixed with local/ or ollama/ is forced to Ollama; cloud/ or openai/ is forced to the cloud proxy.
2. The highest-priority active routing policy whose glob matches the requested model wins (priority ascending).
3. Strategy local = Ollama only. Strategy cloud = cloud only. Strategy auto = honour a model present in the local catalog, otherwise local-first. Strategy cost_aware = free local inference unless a cloud model was explicitly named or local is unhealthy.
4. If the chosen provider is unhealthy the router fails over to the other provider when possible and marks the response degraded.
5. Policies may set max_cost_per_million; cloud routes above the cap are redirected to local when a local fallback is healthy.
6. Policies may set require_approval: the gateway then returns HTTP 403 code=hitl_required instead of executing.
            """,
        ),
        _entry(
            "security",
            "controls",
            "Security controls and enforcement",
            """
Security controls:
- Prompt-injection guard scores instruction overrides, prompt exfiltration, jailbreak personas, fake chat templates, credential extraction, encoded payloads and tool abuse. Action is configured by INJECTION_ACTION (block/flag/allow) with threshold INJECTION_BLOCK_THRESHOLD.
- PII redaction covers email, phone, credit cards (Luhn-validated), US SSN, API keys, JWTs, IBAN, Aadhaar and IPv4. PII_ACTION is redact (default), block, or allow. Redaction happens before content reaches any provider.
- RBAC roles: viewer < auditor < operator < admin. Auditors read the ledger but cannot mutate. Operators can use the copilot and gateway. Only admins decide approval tickets.
- Every mutating administrator tool is fenced by the RBAC tool firewall and requires a human-in-the-loop approval ticket unless it is explicitly low risk.
- Approval tickets expire after HITL_TICKET_TTL_MINUTES. Secrets are encrypted at rest in ticket results with a key derived from SECRET_KEY.
            """,
        ),
        _entry(
            "finops",
            "quotas",
            "FinOps quotas and spend controls",
            f"""
FinOps controls:
- Each tenant key has an RPM limit and an optional daily USD budget. Defaults: {settings.default_rpm_limit} RPM and ${settings.default_daily_budget_usd:.2f}/day.
- Spend resets at UTC midnight. Counters persist in SQLite; RPM uses an in-process 60-second sliding window.
- Cloud cost is estimated per million tokens using CLOUD_PRICING_JSON and reconciled against provider-reported usage after each call. Local Ollama inference has zero marginal cost.
- Quota failures return HTTP 429 with code budget_exceeded or rate_limit_exceeded and a Retry-After header.
            """,
        ),
        _entry(
            "tenancy",
            "keys",
            "Tenant key lifecycle",
            """
Tenant key lifecycle:
- Keys are shown exactly once at creation/rotation. Only an HMAC-SHA256 digest is stored.
- Roles: viewer (read dashboard), auditor (read audit + keys metadata), operator (gateway + copilot), admin (all mutations + approvals).
- Revocation is immediate: authentication rejects inactive or revoked keys.
- Prefer one key per application/environment so budgets and audit trails stay separable.
            """,
        ),
        _entry(
            "operations",
            "runbook",
            "Operational runbook",
            """
Operational runbook:
- Local model missing? Pull it in Ollama, then trigger POST /api/registry/sync or wait for the periodic sync.
- Cloud unreachable or key blank? The router degrades 100% to local Ollama and marks X-Aegis-Degraded: true. Nothing crashes.
- Loop detected (HTTP 429 code=loop_detected)? An agent is repeating an identical request. Fix the agent, wait for the cooldown, or reset the breaker.
- Provider failure storm? Five consecutive upstream errors open the tenant circuit for the configured cooldown.
- Audit retention defaults to 90 days; use the purge tooling or external log shipping for longer retention.
            """,
        ),
        _entry(
            "api",
            "openai-compatibility",
            "OpenAI compatibility surface",
            """
OpenAI compatibility:
- POST /v1/chat/completions supports stream=true (SSE), tools, temperature, top_p, max_tokens, stop, seed and response_format passthrough.
- GET /v1/models lists catalogued models plus provider-prefixed aliases (local/<name>, cloud/<name>).
- POST /v1/embeddings routes to Ollama /api/embed or the cloud /embeddings endpoint.
- Authenticate with Authorization: Bearer sk-aegis-.... Response headers expose routing metadata: X-Aegis-Provider, X-Aegis-Model, X-Aegis-Degraded, X-Aegis-Request-Id, X-Aegis-Cost-USD.
            """,
        ),
        _entry(
            "admin",
            "copilot",
            "Copilot operating guidance",
            """
Copilot operating guidance:
- Read-only tools (system_status, list_models, list_policies, query_audit, list_tenants) run immediately when the role allows.
- Mutating tools (create_tenant, update_tenant, revoke_tenant, rotate_tenant_key, set_tenant_budget, create/update/delete_routing_policy) create approval tickets instead of executing. An admin must approve the ticket in Mission Control.
- trigger_registry_sync and purge_expired_tickets are low risk and execute immediately for operators/admins.
- The copilot never reveals stored API keys; newly issued keys are shown only in the approval result and are encrypted at rest.
            """,
        ),
    ]
    return entries
