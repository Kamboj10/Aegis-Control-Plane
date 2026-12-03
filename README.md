# Aegis-CP · Aegis Control Plane

**A production-grade, local-first AI control plane.** A **FastAPI + React** platform that
exposes an **OpenAI-compatible gateway**, routes hybrid local (Ollama) / cloud inference,
enforces **zero-trust security**, meters **FinOps** budgets, syncs a **model registry**,
gates privileged changes behind **human-in-the-loop approvals**, and ships a dark
**Mission Control** dashboard with an **AI administrator copilot**.

> Local-first. Zero stubs. No cloud required. Clients never see upstream keys.
> If the cloud key is blank or unreachable, **everything falls back to Ollama** — nothing crashes.

---

## Table of contents

- [Highlights](#highlights)
- [Architecture](#architecture)
- [Quick start (local)](#quick-start-local)
- [Quick start (Docker)](#quick-start-docker)
- [Configuration](#configuration)
- [Authentication](#authentication)
- [OpenAI-compatible gateway](#openai-compatible-gateway)
- [Hybrid routing](#hybrid-routing)
- [Security](#security)
- [FinOps](#finops)
- [AI Administrator Copilot + HITL](#ai-administrator-copilot--hitl)
- [Mission Control dashboard](#mission-control-dashboard)
- [Model registry sync](#model-registry-sync)
- [API surface](#api-surface)
- [Project layout](#project-layout)
- [Development & testing](#development--testing)
- [Security checklist](#security-checklist)

---

## Highlights

- **OpenAI-compatible** `/v1/chat/completions` (incl. **SSE streaming**), `/v1/embeddings`, `/v1/models`.
- **Local-first hybrid routing**: `local/`, `cloud/`, glob routing policies, `local`/`cloud`/`auto`/`cost_aware`,
  provider-health fallback, **graceful 100% Ollama fallback**, price-cap redirect, degraded retry.
- **Zero-trust**: HMAC-SHA256 key hashing, `sk-aegis-…`, RBAC (`viewer<auditor<operator<admin`), prompt-injection
  screening, PII detection + redaction, loop/flood circuit breaker, safe error envelopes, CORS allowlist.
- **FinOps**: per-key RPM + daily USD, reservation/settlement, cloud pricing (1M tokens), `max_cost_per_million`,
  budget tracking, append-only audit ledger.
- **Cloud credential isolation**: master `CLOUD_API_KEY` server-side only; never returned/forwarded/logged.
- **Model registry sync**: Ollama `/api/tags` + `/show`, cloud `/models`, versioned knowledge base, background loop.
- **AI Admin Copilot**: LLM-first strict-JSON planner + deterministic fallback, **tool firewall**, read-only tools,
  **HITL** tickets, secrets **Fernet-encrypted at rest**, admin-only reveal, idempotent state machine, TTL purge.
- **Mission Control**: React 18 + TS + Tailwind dark UI, custom SVG charts, no charting dependency.
- **Observability**: hardware telemetry (psutil + nvidia-smi), provider health, `/healthz`, structured audit, `X-Aegis-*`.
- **No stubs / no mocks in production**; async end-to-end; **TDD**; **≥80% coverage** (~88%).

---

## Architecture

See **[ARCHITECTURE.md](./ARCHITECTURE.md)** for layered design, request lifecycle, security model,
routing algorithm, data model, and extension points.

```
React Mission Control ─► FastAPI admin /api ─┐
OpenAI-compatible apps ─► /v1 gateway ───────┼─► Hybrid router ─► Ollama (local-first)
AI copilot ─► admin agent ─► HITL tickets ───┘                 └─► Cloud (optional, key-isolated)
                                   │                            ┌─ FinOps + circuit + injection + PII
                                   ▼                            └─ append-only audit + telemetry
                              SQLite / Postgres
```

---

## Quick start (local)

### 1. Local inference (Ollama)

Install [Ollama](https://ollama.com), then:

```bash
ollama pull llama3.1
ollama serve                      # native daemon on http://127.0.0.1:11434
```

### 2. Backend

```bash
cd backend
python3.12 -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env              # then edit; SET a long random SECRET_KEY
# optional cloud (leave CLOUD_API_KEY empty for 100% local):
#   CLOUD_BASE_URL=https://api.openai.com/v1
#   CLOUD_API_KEY=...

uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

Backend on **http://localhost:8000** · docs **/docs** · `/healthz`.

**Bootstrap admin key:** on first boot with an empty DB, Aegis mints a bootstrap admin.
- Set `ADMIN_BOOTSTRAP_KEY=sk-aegis-…` to choose it, **or**
- read the generated key once from `backend/.aegis_bootstrap_key` (chmod 600; delete after use).
Rotate it immediately.

### 3. Frontend

```bash
cd frontend
npm install
npm run dev                       # http://localhost:5173 (proxies /api + /v1 → :8000)
# or production build:
npm run build                     # → frontend/dist (served by nginx or backend)
```

Open **http://localhost:5173**, paste your `sk-aegis-…` key.

**Single origin:** `npm run build`, then serve backend on :8000; FastAPI serves `frontend/dist`
with SPA fallback automatically (if `frontend/dist` exists).

---

## Quick start (Docker)

```bash
cp .env.example .env
# REQUIRED: SECRET_KEY=$(python -c "import secrets; print(secrets.token_urlsafe(48))")
# optional: ADMIN_BOOTSTRAP_KEY=..., CLOUD_API_KEY=..., OLLAMA_BASE_URL=...

docker compose up --build
```

- Frontend **http://localhost:8080** (nginx + SPA + API proxy)
- Backend **http://localhost:8000**
- First-boot admin key: set `ADMIN_BOOTSTRAP_KEY`, else read `/app/data/.aegis_bootstrap_key`
  in the `aegis-data` volume.
- **Local inference**, pick one:
  - host Ollama: `OLLAMA_BASE_URL=http://host.docker.internal:11434` (default), or
  - bundled: `docker compose --profile ollama up --build`
    then `docker exec -it aegis-ollama ollama pull llama3.1`
    and `OLLAMA_BASE_URL=http://ollama:11434`.

---

## Configuration

All settings via env / `.env`. **No secrets in code.** See `backend/.env.example` + `.env.example`.

| Variable | Default | Notes |
|---|---|---|
| `SECRET_KEY` | generated | **Required in prod.** HMAC key hashing + Fernet ticket vault. |
| `ENVIRONMENT` | development | development/staging/production/test |
| `DATABASE_URL` | `sqlite+aiosqlite:///./aegis.db` | async URL; Postgres + asyncpg supported |
| `ADMIN_BOOTSTRAP_KEY` | _(blank)_ | first-boot admin; else generated file |
| `BOOTSTRAP_KEY_FILE` | `.aegis_bootstrap_key` | retrieval path for generated key |
| `CORS_ORIGINS` | localhost:5173/8080… | comma-separated |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | native local daemon |
| `OLLAMA_DEFAULT_MODEL` | `llama3.1` | |
| `OLLAMA_TIMEOUT_SECONDS` | `180` | |
| `CLOUD_BASE_URL` | `https://api.openai.com/v1` | any OpenAI-compatible |
| `CLOUD_API_KEY` | _(blank)_ | **blank ⇒ 100% local**; server-side only |
| `CLOUD_DEFAULT_MODEL` | `gpt-4o-mini` | |
| `CLOUD_MONTHLY_BUDGET_USD` | `250` | |
| `CLOUD_PRICING_JSON` | built-in | USD/1M `{input,output}` per model |
| `LOCAL_COST_PER_MILLION_TOKENS` | `0` | |
| `DEFAULT_RPM_LIMIT` | `60` | per-key |
| `DEFAULT_DAILY_BUDGET_USD` | `5.0` | per-key |
| `MAX_REQUEST_TOKENS` / `MAX_RESPONSE_TOKENS` | `32768` / `4096` | |
| `MAX_MESSAGES_PER_REQUEST` | `128` | |
| `INJECTION_ACTION` | `block` | block/flag/allow |
| `INJECTION_BLOCK_THRESHOLD` | `0.7` | |
| `PII_ACTION` | `redact` | redact/block/allow |
| `CIRCUIT_BREAKER_*` | `25/60/120` | threshold/window/cooldown |
| `QUOTA_RESERVATION_TTL_SECONDS` | `300` | |
| `HITL_TICKET_TTL_MINUTES` | `30` | |
| `REGISTRY_SYNC_ON_STARTUP` | `true` | |
| `REGISTRY_SYNC_INTERVAL_MINUTES` | `30` | |
| `TELEMETRY_INTERVAL_SECONDS` | `10` | |
| `PROVIDER_HEALTH_TTL_SECONDS` | `15` | |
| `AUDIT_RETENTION_DAYS` | `90` | |

---

## Authentication

Clients authenticate **only** with Aegis keys. Upstream cloud keys are never exposed.

```
Authorization: Bearer sk-aegis-<48-byte-urlsafe-random>
```

- Server stores **HMAC-SHA256** + `sk-aegis-…xxxx` display prefix; plaintext returned **once**.
- `POST /api/keys` (admin) mints; `POST /api/keys/{id}/rotate`; `DELETE` revokes; `PATCH` updates.
- Roles: **viewer** < **auditor** < **operator** < **admin**; per-route enforcement; safe 401/403.
- 1st-party key management + copilot share the same key; no separate session system.

---

## OpenAI-compatible gateway

Base URL `http://localhost:8000/v1`, header `Authorization: Bearer sk-aegis-…`.

```bash
# chat (non-stream)
curl localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer $AEGIS_KEY" -H 'Content-Type: application/json' \
  -d '{"model":"local/llama3.1","messages":[{"role":"user","content":"Hello"}]}'

# streaming SSE
curl -N localhost:8000/v1/chat/completions \
  -H "Authorization: Bearer $AEGIS_KEY" -H 'Content-Type: application/json' \
  -d '{"model":"gpt-4o-mini","messages":[{"role":"user","content":"Hi"}],"stream":true}'

# embeddings
curl localhost:8000/v1/embeddings \
  -H "Authorization: Bearer $AEGIS_KEY" -H 'Content-Type: application/json' \
  -d '{"model":"local/nomic-embed-text","input":["hello","world"]}'

# models
curl localhost:8000/v1/models -H "Authorization: Bearer $AEGIS_KEY"
```

Works with official OpenAI SDKs by pointing `base_url` at `…/v1` and `api_key` at `sk-aegis-…`.

**Response headers:** `X-Aegis-Request-Id`, `X-Aegis-Provider`, `X-Aegis-Model`, `X-Aegis-Policy`,
`X-Aegis-Degraded`, `X-Aegis-Risk-Score`, `X-Aegis-Cost-USD`, `X-Aegis-Budget-Remaining`,
`X-Aegis-Elapsed-Ms`. **Errors:** RFC-style `{ "error": { message, type, code, request_id } }`;
`401` auth, `403` RBAC, `400` validation/`400` injection-blocked, `402`/`429` quota, `429` circuit,
`502` provider (after fallback), `500` safe generic.

---

## Hybrid routing

1. **Explicit prefix:** `local/<model>` → Ollama; `cloud/<model>` → cloud (then local fallback).
2. **Routing policies:** priority-ordered glob match; `local`/`cloud`/`auto`/`cost_aware`;
   `local_model`/`cloud_model` overrides; `max_cost_per_million`; `require_approval`.
3. **Default `auto`:** local-first; cloud for explicit cloud model or local-unhealthy; cloud only if
   configured+healthy; `cost_aware` adds price cap; **price cap exceeded → local**.
4. **Fallback:** provider error → other provider → degraded retry; **never crash**; cloud disabled ⇒ local.
5. **Loop breaker** per tenant fingerprint + consecutive-failure circuit.

---

## Security

- **Zero-trust keys**, HMAC-SHA256, timing-safe compare, no plaintext persistence.
- **RBAC** ladder + copilot **tool firewall** (`min_role`, `requires_approval`, risk); unknown denied.
- **Prompt-injection screening** (block/flag/allow) incl. echo; **PII detection + redaction** before
  any provider call; findings store spans not values; **PII never logged**.
- **Loop/flood circuit breaker**; **safe error envelopes**; **no secret/stack/SQL leakage**;
  CORS allowlist; rate limits; budget caps; **append-only audit**.
- **HITL**: privileged tools create tickets; admin-only decide; `begin_nested` atomic execution;
  **Fernet-encrypted** secrets at rest; **revealed only to admin post-approval**; TTL; `confirm=true`.
- **Frontend**: no raw key rendering except one-time reveal; bearer-only; 401 auto-logout; no `dangerouslySetInnerHTML`.

---

## FinOps

- **Per-key RPM** sliding window + **daily USD** with reservation→settlement; `429`/`402`.
- **Cost estimation** USD/1M (local 0; cloud `CLOUD_PRICING_JSON`; `default`; `max_cost_per_million`;
  `CLOUD_MONTHLY_BUDGET_USD`); cost + tokens + latency + risk on every audit row.
- **Dashboard** KPIs, 12×2h timeseries, top models, local/cloud split, budget remaining, pending approvals.

---

## AI Administrator Copilot + HITL

`POST /api/copilot/chat` (operator+). **LLM-first** strict-JSON planner (local→cloud) with
**deterministic heuristic fallback**. Tools (`GET /api/copilot/tools`, admin-gated catalog):

- **Read-only (auto):** `system_status`, `list_models`, `query_audit`, `list_tenants`, `list_policies`,
  `trigger_registry_sync`, `purge_expired_tickets`.
- **Privileged (HITL):** `create_tenant`, `update_tenant`, `revoke_tenant`, `rotate_tenant_key`,
  `set_tenant_budget`, `create_routing_policy`, `update_routing_policy`, `delete_routing_policy`.
  **Never execute inline** → `approval_tickets`.
- **Approvals** `/api/hitl/*`: list/get (auditor+); **approve/reject (admin)**; `confirm=true`; note;
  `purge`. Idempotent; expired→`410`, conflict→`409`; secrets encrypted + admin-only reveal.
  Raw model output is never trusted to bypass policy.

---

## Mission Control dashboard

Dark, responsive, no external chart lib. Login → **Overview** (KPIs, traffic/token/area,
providers, hardware gauges, top models, recent audit) · **Gateway Keys** · **Model Registry** ·
**Routing Policies** · **AI Copilot** · **Approvals** (+live badge) · **Audit Ledger** ·
**Telemetry** (CPU/mem/disk, per-core, net, GPU, providers, history) · **System**. Role-aware UI.
Built `frontend/dist`. `npm run build`.

---

## Model registry sync

Ollama `/api/tags` + `/api/show`; cloud `/models`; upsert; inactive-mark; versioned knowledge;
`SyncResult`; startup + interval + `POST /api/registry/sync`; `/api/registry/status`,
`/api/registry/sync/status`; `/api/registry/models`, `/api/registry/knowledge`. Provider failure
recorded, never wipes catalog, never crashes startup.

---

## API surface

**Gateway** `/v1/chat/completions` `/v1/embeddings` `/v1/models`.
**System** `/healthz` `/api/system/health` `/api/system/config` `/api/system/me`.
**Dashboard** `/api/dashboard/overview`.
**Keys** `GET/POST /api/keys` `GET/PATCH/DELETE /api/keys/{id}` `POST /api/keys/{id}/rotate`.
**Policies** `GET/POST /api/policies` `GET/PATCH/DELETE /api/policies/{id}`.
**Registry** `/api/registry/models` `/knowledge` `/status` `POST /sync` `/sync/status`.
**Telemetry** `/api/telemetry/snapshot` `/providers` `/history`.
**Audit** `GET /api/audit`.
**Copilot** `/api/copilot/tools` `POST /api/copilot/chat`.
**HITL** `/api/hitl/tickets*` `/approve` `/reject` `/purge`.
**Docs** `/docs` `/redoc` `/openapi.json`. See ARCHITECTURE + `/docs`.

---

## Project layout

```
aegis-control-plane/
├── ARCHITECTURE.md
├── README.md
├── docker-compose.yml
├── .env.example
├── backend/
│   ├── app/
│   │   ├── main.py  config.py  database.py  errors.py
│   │   ├── models/ schemas/ security/ services/
│   │   ├── router/            quota · circuit · hybrid
│   │   ├── gateway/           proxy · providers · stream
│   │   ├── telemetry/         ollama · cloud · hardware · health
│   │   ├── registry/          sync · knowledge
│   │   ├── admin_agent/       copilot · tools · runner · hitl
│   │   └── api/               keys · policies · registry · telemetry · dashboard · audit · copilot · hitl · system
│   ├── tests/                 128 tests · TDD · ~88% coverage
│   ├── Dockerfile  requirements.txt  pytest.ini  .coveragerc
│   ├── .env.example  .gitignore
├── frontend/
│   ├── src/
│   │   ├── pages/ components/ lib/
│   ├── Dockerfile  nginx.conf
│   ├── package.json  vite.config.ts  tailwind.config.js  tsconfig.json
│   └── .gitignore
```

---

## Development & testing

```bash
# backend tests (TDD · async · isolated DB · fake Ollama/cloud)
cd backend
.\.venv\Scripts\python.exe -m pytest tests -q            # 128 passing

# coverage (≥80% target; ~88%)
.\.venv\Scripts\python.exe -m coverage run -m pytest tests
.\.venv\Scripts\python.exe -m coverage report -m

# type-check + format
npx tsc --noEmit                                          # backend repo root; frontend:
cd frontend && npx tsc --noEmit

# frontend build
npm run build
```

**TDD workflow** (mandatory): write failing test → RED → minimal impl → GREEN → refactor →
re-verify → coverage. Tests never assert self-equality; never weakened to pass.

---

## Security checklist (before any commit / deploy)

- [ ] `SECRET_KEY` strong + env-provided; **no hardcoded secrets** anywhere
- [ ] `.env`, `.aegis_bootstrap_key`, `*.db` gitignored; `.env.example` has placeholders only
- [ ] `CLOUD_API_KEY` server-side only; never returned/logged/forwarded
- [ ] inputs validated (Pydantic; size/message limits); parameterized queries
- [ ] prompt-injection + PII policies configured; output screening on
- [ ] RBAC + HITL for privileged tools; `confirm=true`; admin-only decide
- [ ] rate limits + per-key budgets; circuit breaker; `max_cost_per_million`
- [ ] safe error envelope; no stack/SQL/secret leakage; no console logging of secrets
- [ ] CORS allowlist; CSRF-safe (bearer, no cookies); SPA fallback excludes API
- [ ] non-root container, `no-new-privileges`, `cap_drop`, healthchecks, volume for DB
- [ ] `npm audit` / `pip-audit`; dependencies pinned + lockfile committed
- [ ] `tsc --noEmit` + `npm run build` + full `pytest` + coverage green

---

## Contributing

See ARCHITECTURE §12. Keep files <800 lines, functions <50, immutability, comprehensive
error handling, no `any`, no secrets, **no stubs/placeholders**. TDD; 80%+ coverage.
