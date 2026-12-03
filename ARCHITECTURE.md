# Aegis-CP — Architecture

**Aegis Control Plane (Aegis-CP)** is a local-first AI governance layer. It exposes an
**OpenAI-compatible inference gateway** to client applications while holding all upstream
credentials, enforcing zero-trust security, metering FinOps budgets, synchronizing a model
registry, gating privileged changes behind human approval, and shipping a dark **Mission
Control** dashboard. Everything runs without a cloud account: **Ollama is always the
fallback; cloud is strictly optional.**

---

## 1. System context

```
                         ┌──────────────────────────────────────────────────────────┐
   Applications          │                     Aegis-CP                              │
  (OpenAI SDKs,          │                                                          │
   agents, curl)  ───────►  ┌──────────────┐   local-first   ┌────────────────────┐  │
   Authorization:         │  │  /v1 gateway │────────────────►│  Ollama daemon     │  │
   Bearer sk-aegis-…      │  │  (OpenAI     │   graceful     │  http://127.0.0.1  │  │
                          │  │   compatible)│   fallback     │  :11434            │  │
                          │  └──────┬───────┘                └────────────────────┘  │
                          │         │ cloud-only / healthy / cost-aware                │
                          │         ▼                                                │
   Operators    ─────────►  ┌──────────────┐   optional      ┌────────────────────┐  │
   (admin / operator /    │  │ Admin API    │────────────────►│  Cloud provider    │  │
    auditor / viewer)     │  │  /api/*      │   master key    │  OpenAI-compatible │  │
   Mission Control SPA    │  └──────┬───────┘   server-side   │  CLOUD_BASE_URL    │  │
   React + Tailwind       │         │                        └────────────────────┘  │
                          │         ▼                                                │
   Copilot ──────────────►│  ┌──────────────┐   HITL        ┌────────────────────┐  │
   (AI admin agent)       │  │  Admin agent │──────────────►│  Approval engine   │  │
                          │  └──────────────┘   tickets      │  (Fernet vault)    │  │
                          │                                  └────────────────────┘  │
                          │         │                                                │
                          │         ▼                                                │
                          │  ┌──────────────┐   append-only ┌────────────────────┐  │
                          │  │  FinOps +    │──────────────►│  Audit ledger      │  │
                          │  │  RBAC +      │               │  SQLite/Postgres   │  │
                          │  │  circuit     │               └────────────────────┘  │
                          │  └──────────────┘                                      │
                          └──────────────────────────────────────────────────────────┘
```

---

## 2. Backend layered architecture (`backend/app/`)

Strict layering; each layer depends only on layers below it.

| Layer | Package | Responsibility |
|-------|---------|----------------|
| **HTTP** | `app.main`, `app.api.*`, `app.gateway.*` | FastAPI app factory, CORS, request-id middleware, RFC-style error envelope, SPA hosting, routers. |
| **Schemas** | `app.schemas.*`, `app.models.*` | Pydantic v2 input/output validation (reject unknown fields, bound sizes, naive-UTC ↔ `Z` ISO at the edge). |
| **Security** | `app.security.*` | HMAC-SHA256 key hashing, bootstrap admin, RBAC role ladder, prompt-injection scanner, PII redaction, Fernet ticket vault. |
| **Gateway** | `app.gateway.*` | OpenAI-compatible `/v1/chat/completions`, `/v1/embeddings`, `/v1/models`; SSE streaming; preflight; output screening; telemetry. |
| **Routing** | `app.router.*` | `HybridRouter`, policy resolution, model normalization, FinOps quota reservations, per-tenant loop/flood circuit breaker. |
| **Providers** | `app.telemetry.{ollama,cloud}`, `app.gateway.providers` | `httpx` async clients; error normalization; retryable classification; OpenAI↔Ollama translation. |
| **Registry** | `app.registry.*` | Model-catalog sync from Ollama `/api/tags` + `/show` and cloud `/models`; versioned knowledge base; `last_sync_age_seconds`. |
| **Admin agent** | `app.admin_agent.*` | Tool firewall, strict-JSON LLM planner with deterministic fallback, read-only executor, HITL approval engine + encrypted result vault. |
| **Services** | `app.services.*` | `write_audit`, key lifecycle, `CostEstimator`. |
| **Persistence** | `app.database`, `app.models.entities` | SQLAlchemy 2 async; `AsyncSessionLocal`; naive-UTC `utcnow`; `init_models`. |
| **Telemetry** | `app.telemetry.*` | `psutil` hardware sampler + ring buffer; `ProviderHealthMonitor` (TTL); `history_payload`. |
| **Config** | `app.config` | `pydantic-settings`, `.env`, `get_settings` (cached), `reset_settings_cache`, `safe_summary` (secrets removed). |

### Request lifecycle (`/v1/chat/completions`)

```
auth (sk-aegis, HMAC lookup, active, not revoked)
  → RBAC (viewer+)
  → request validation (Pydantic; size/message limits; model; no reserved fields)
  → request fingerprint → circuit breaker (loop + provider-failure)
  → PROMPT-INJECTION scan (score; block | flag | allow; audit on block)
  → PII scan + REDACT before any provider call (finding spans only, never values)
  → FinOps quota PRE-FLIGHT + reservation (RPM + daily USD; 429/402 on exceed; release on finish)
  → HYBRID ROUTE (prefixes; glob policy; strategy; health; cloud-enabled; price-cap)
      ├─ provider call (Ollama or cloud, server-side master key for cloud)
      ├─ LOCAL-FIRST FALLBACK on provider failure
      └─ degraded retry with reduced tokens/messages
  → OUTPUT screening (injection echo + PII on completion; safe replacement)
  → cost estimate (pricing; local = 0; cloud per 1M)
  → quota SETTLE (record usage; release reservation)
  → AUDIT row (append-only; tokens; cost; latency; risk; detail; IP)
  → response + X-Aegis-* headers (provider, model, policy, cost, risk, degraded, request-id)
```

Streaming emits OpenAI-style `chat.completion.chunk` SSE + `[DONE]`, tees text for output
screening, and **finalizes usage + audit in a fresh DB session under `asyncio.shield`**
(no request-session use across the async generator).

### Copilot flow (`/api/copilot/chat`)

```
message → role check (operator+)
  → LLM-first planner (local then cloud; strict JSON {reply, plan[]})
      → on ANY error/empty: deterministic heuristic planner
  → per step: check_tool_access (single authority; RBAC + firewall; unknown → deny)
      ├─ read-only tool      → execute (fresh session; output sanitized; never raw secrets)
      └─ privileged tool     → ApprovalEngine.create_ticket (NEVER executes inline)
  → audit (`copilot.chat`)
  → CopilotChatResponse {reply, plan, tool_results, tickets, provider, model, latency_ms}
```

**HITL approval** (`/api/hitl/*`, admin-only decide):

```
ticket(pending, payload, risk, source, TTL)  →  approve|reject(actor, note)
  → re-validate args  →  re-check access  →  execute inside session.begin_nested()
  → result sanitized  →  sensitive fields Fernet-encrypted at rest
  → secrets revealed ONLY to admin in ticket output after approval
  → idempotent state machine; expired/conflict → 410/409; purge_expired
```

---

## 3. Security model (zero-trust)

- **AuthN.** Clients present `Authorization: Bearer sk-aegis-…`. Server stores only
  `HMAC-SHA256(secret_key, key)` + non-secret display prefix. Plaintext key returned
  exactly once at create/rotate. Timing-safe compare. Inactive/revoked rejected.
  **Bootstrap:** first boot on empty DB mints admin (`ADMIN_BOOTSTRAP_KEY` or generated +
  `0600` file `.aegis_bootstrap_key`). No default hardcoded secret in code.
- **AuthZ / RBAC.** `viewer(0) < auditor(1) < operator(2) < admin(3)`. Per-route minimums.
  Copilot tool firewall mirrors the same ladder + `requires_approval`. Unknown → deny.
- **Tenant isolation.** All usage, quota, audit, tickets keyed by `tenant_key_id`.
  No cross-tenant reads. `last_used_at` updated best-effort.
- **Cloud key isolation.** `CLOUD_API_KEY` exists only in backend memory. Never returned
  by any API, never logged, never forwarded to clients, never in `safe_summary`. Clients
  only ever hold `sk-aegis-*`. Non-OpenAI fields stripped before cloud forwarding.
- **Prompt-injection defense.** Weighted regex/heuristic scanner on every input message
  (and screens completion echo). Score ∈ [0,1]. `injection_action`: `block`(≥threshold
  reject+audit, risk to circuit) | `flag`(annotate) | `allow`. Role/system spoofing,
  "ignore previous instructions", exfil prompts, tool-name smuggling, invisible Unicode.
- **PII defense.** Detects email, phone, SSN, credit card (Luhn), IPv4, secrets/keys,
  address-like. `pii_action`: `redact`(mask before provider, never log value) | `block`
  | `allow`. Findings persist **category + character spans only**.
- **Loop / flood circuit breaker.** Per-tenant request fingerprint (canonicalized
  model+messages+params). Repetitive identical request bursts → `429`. Consecutive
  provider failures → provider circuit opens → fallback + `429` after cooldown. Injectable
  clock; `reset()`. `X-Aegis-*` not weakened.
- **FinOps.** Per-key **RPM** sliding window + **daily USD** reservation. `max_cost_per_million`
  policy cap → local fallback. Estimated cost recorded; `spent_usd` accrues; budget
  remaining computed; `quota snapshot/reset`. Cost unknown → conservative `default`.
- **Audit.** Append-only `audit_logs`: actor, tenant, action, resource, status, IP,
  provider, model, tokens, cost, latency, risk, structured `detail`, request-id. Never
  contains secrets/PII. Retention `AUDIT_RETENTION_DAYS`.
- **HITL secret handling.** Sensitive ticket fields Fernet-encrypted (key derived from
  `SECRET_KEY`, domain-separated) at rest; revealed only to admins post-approval;
  **never logged**.
- **Safe errors.** No stack traces / SQL / provider internals to clients. `500` generic +
  request-id. `ProviderError` → `502`-style with provider name only. No `console.log`
  secrets. Frontend sends key only as bearer; stores in `localStorage`; clears on 401.
- **Transport/web.** CORS allowlist; `no-new-privileges`, `cap_drop: ALL`, non-root
  container user; nginx security headers; SPA fallback excludes `/api`+`/v1`.

---

## 4. Hybrid routing

```
explicit prefix  local/<m> → local(strip)   cloud/<m> → cloud(strip, needs key+healthy else local)
        │ no prefix
routing policies (priority asc, glob match on model; tries raw AND stripped name)
        │ first match → strategy:
   local        → Ollama; (cloud not consulted)
   cloud        → cloud first; fallback local
   auto         → local first; explicit cloud model → cloud; local unhealthy → cloud(if avail)
   cost_aware   → local first; cloud only if healthy AND (no cap OR price ≤ max_cost_per_million)
        │ no match → auto
provider health (TTL cache; Ollama / + /api/version; cloud /models; never hard-fails app)
cloud disabled (no CLOUD_API_KEY) → 100% local
provider error → flip to other provider → degraded retry (fewer messages/tokens) → never crash
```

Policies seeded on first boot (`local-first`, `cloud-embeddings`); CRUD at `/api/policies`
(admin); ordering by `priority`; `require_approval` hooks HITL.

---

## 5. Model registry synchronization

`ModelRegistrySync.sync(session)`:
1. **Local:** `GET /api/tags` → `POST /api/show` per model → upsert `models` row
   (`provider=local`, family, parameter_size, quantization, context_length, size_bytes,
   digest, capabilities, raw_metadata, first_seen/last_seen). Mark missing inactive.
2. **Cloud:** `GET {CLOUD_BASE_URL}/models` (if enabled) → upsert `provider=cloud`.
3. **Knowledge:** seed/refresh versioned admin knowledge (`knowledge` table; `version`).
4. **Result:** `SyncResult` (counts, deactivated, errors, duration). Background loop every
   `REGISTRY_SYNC_INTERVAL_MINUTES`; `REGISTRY_SYNC_ON_STARTUP`; manual `POST /api/registry/sync`.
   Health cross-checked. Never crashes startup on provider failure.

---

## 6. Data model (`app/models/entities.py`)

| Table | Key fields |
|-------|-----------|
| `tenant_keys` | id, name, `key_hash`, `key_prefix`, role, is_active, rpm_limit, daily_budget_usd, spent_usd, created_at, last_used_at, revoked_at, notes |
| `routing_policies` | id, name, description, priority, match_pattern, strategy, local_model, cloud_model, max_cost_per_million, require_approval, is_active, timestamps |
| `models` (catalog) | id, provider, name, display_name, family, parameter_size, quantization, context_length, size_bytes, digest, capabilities, raw_metadata, is_active, first/last_seen_at |
| `knowledge` | id, category, key, title, content, source, version, updated_at |
| `audit_logs` | id, request_id, created_at, tenant_key_id, tenant_name, action, resource, status, ip_address, provider, model, prompt_tokens, completion_tokens, cost_usd, latency_ms, risk_score, detail(JSON) |
| `approval_tickets` | id, created_at, expires_at, tenant_*, action_type, title, summary, risk_level, status, payload(JSON, secrets encrypted), result, decided_by, decided_at, decision_note, error, source |

Naive UTC internally; serialized `…Z`. SQLite default; async driver required for Postgres.

---

## 7. Frontend (`frontend/`, "Mission Control")

React 18 + TypeScript + Vite + Tailwind. **Dark mission-control** design system (deep
space palette, cyan signal, custom scrollbars, animated rail, reduced-clutter tables,
**custom dependency-free SVG charts**: area, sparkline, gauge ring, bar lists, split bar).

Auth: paste `sk-aegis-…` → `/api/system/me`; role read from identity; admin-only actions
hidden; `UNAUTHORIZED_EVENT` auto-logout on 401; token in `localStorage`.

Pages (router + protected layout, sidebar + system-pulse topbar + live pending-approvals badge):

| Route | Page | Backend |
|-------|------|---------|
| `/login` | sign-in | `/api/system/me` |
| `/` | Overview | `/api/dashboard/overview` (+15s poll) |
| `/keys` | Gateway Keys | `/api/keys*` CRUD + rotate + revoke + budgets |
| `/registry` | Model Registry | `/api/registry/*`, sync, knowledge |
| `/policies` | Routing Policies | `/api/policies*` |
| `/copilot` | AI Copilot | `/api/copilot/chat`, `/api/copilot/tools` |
| `/approvals` | HITL Approvals | `/api/hitl/tickets*` (approve/reject/purge; admin) |
| `/audit` | Audit Ledger | `/api/audit` filters + pagination + detail |
| `/telemetry` | Telemetry | `/api/telemetry/snapshot` (5s poll), hardware, GPU, per-core, providers |
| `/system` | System | `/api/system/config`, `/api/system/health`, RBAC, tools, connect snippet |

**API contracts are explicit TypeScript types mirroring backend Pydantic schemas.** Errors
surface toast + inline; empty/loading/error states everywhere; no `any`-typed core.

**Production:** `npm run build` → `dist`; nginx serves SPA + reverse-proxies `/api`,
`/v1` (SSE `proxy_buffering off`), `/healthz`, `/docs`; SPA `try_files` fallback. Backend
also serves `dist` with `SPAStaticFiles` fallback for single-origin local runs.

---

## 8. FinOps model

`CostEstimator` (USD / 1M tokens): local = `LOCAL_COST_PER_MILLION_TOKENS` (0); cloud per
`CLOUD_PRICING_JSON` (`input`/`output`, fallback `default`); strips `local/`/`cloud/`;
case-insensitive; policy `max_cost_per_million` cap → local; monthly `CLOUD_MONTHLY_BUDGET_USD`.
Per-key daily USD + RPM; `spent_usd`; `budget_remaining`. Costs recorded on every gateway
row; rolled into dashboard KPIs/timeseries/top-models. Unknown pricing → `default`, never crash.

---

## 9. Resilience & graceful degradation

- Cloud blank key / unreachable → **100% local**, never crash; provider health cached TTL.
- Provider error → fallback other provider → **degraded retry** (shortened context/tokens).
- Registry sync provider failure → recorded `errors`, catalog not wiped, startup unaffected.
- Streaming: exceptions mid-stream → SSE error chunk + `[DONE]`; audit still finalized.
- DB: `init_models` idempotent; health `/healthz` + `/api/system/health`; `dispose_engine`.
- Background loops `CancelledError`-safe; exceptions logged, loop continues; cancelled on shutdown.
- Unhandled → `500` + request-id; structured logging; no sensitive data.

---

## 10. Deployment

`docker-compose.yml`: `backend` (non-root, `SECRET_KEY` required, `/app/data` volume,
healthcheck, `no-new-privileges`, `cap_drop`, proxy-headers), `frontend` (nginx, depends_on
backend healthy), optional `ollama` profile. Single `.env`. Backend `Dockerfile`
multi-stage slim, venv, `uvicorn`, `HEALTHCHECK`. Frontend `Dockerfile` node→nginx.
Host-run Ollama reached via `host.docker.internal`; bundled via `--profile ollama`.
Frontend single-origin alternative: backend mounts `frontend/dist`.

---

## 11. Testing strategy

`pytest` + `pytest-asyncio` (`asyncio_mode=auto`, `asyncio_default_fixture_loop_scope=function`)
+ `httpx` + `pytest-cov`. Session-scoped `TestClient`; isolated temp SQLite; env set before
app import; `FakeOllama`/`FakeCloud` injected into `app.state`; provider-health seeding;
quota/circuit reset; HMAC keys minted through real service. **TDD**: RED→GREEN→REFACTOR;
coverage `concurrency = thread,greenlet`. **≥80%** target; current **~88%**.

Coverage areas: security (injection matrix, PII+spans, RBAC, vault round-trip, key lifecycle,
bootstrap), routing (prefixes, glob, priority, strategies, cap, fallback, quota, circuit,
fingerprint, clock), gateway (shape, SSE, output screening, fallback, embeddings, models,
auth, injection, quota, streaming-finalize, degraded), API (keys, policies, registry,
dashboard, audit, telemetry, system, `/me`), copilot/HITL (planner fallback, allowlist,
approval lifecycle, secret encryption/reveal, purge, unknown-deny), providers (Ollama +
cloud via `httpx.MockTransport`), registry sync, hardware, health. Frontend verified by
`tsc --noEmit` + `vite build`.

---

## 12. Extension points

- **RoutingPolicy** rows; `HybridRouter.select_policy`; strategies.
- **Copilot tools**: add `ToolSpec` + handler in `app.admin_agent.tools`; choose
  `requires_approval`; executor auto-enforces firewall + HITL.
- **Providers**: implement `chat`/`stream_chat`/`embed`/`list_models`/`health`; wire into
  `HybridRouter` + `ProviderHealthMonitor`.
- **Knowledge**: `register_knowledge` entries (category/key/version).
- **Pricing**: `CLOUD_PRICING_JSON`.
- **Storage**: `DATABASE_URL` async driver.
- **Frontend pages**: add route + typed API method + panels; reuse chart + component library.
