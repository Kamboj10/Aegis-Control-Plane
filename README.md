# Aegis-CP · Aegis Control Plane

**Production-grade, local-first AI control plane.** **FastAPI + React** app that exposes an **OpenAI-compatible gateway**, routes hybrid local (Ollama) / cloud inference, enforces **zero-trust security**, meters **FinOps**, syncs a **model registry**, gates privileged changes behind **human-in-the-loop approvals**, and ships a dark **Mission Control** dashboard with an **AI admin copilot**.

> Local-first. No cloud required. **Blank `CLOUD_API_KEY` ⇒ 100% Ollama, never crashes.** Clients never see upstream keys. **No stubs.**

## One-click start (nothing to type)

- **Windows:** double-click `start.bat` (or `.\start.ps1`)
- **macOS/Linux:** `./start.sh`

It auto-creates `backend/.venv` + installs deps, writes a safe gitignored `backend/.env` (**prints your admin key once**), starts Ollama if present, builds `frontend/dist`, and serves everything on **http://localhost:8000**.

**Sign in:** `http://localhost:8000` + `sk-aegis-...`.

## Manual

```bash
# local model
ollama pull llama3.1 && ollama serve                 # http://127.0.0.1:11434

# backend
cd backend
python3.12 -m venv .venv && .\.venv\Scripts\Activate.ps1   # bash: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                                  # set SECRET_KEY (long random; required in production)
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000

# frontend (separate terminal)
cd frontend && npm install && npm run dev             # http://localhost:5173
# or single-origin: npm run build, serve backend on :8000 (FastAPI serves dist + SPA fallback)
```

### Docker

```bash
cp .env.example .env        # set SECRET_KEY=<long random>; required
docker compose up --build   # frontend :8080, backend :8000
# local AI: host Ollama (OLLAMA_BASE_URL=http://host.docker.internal:11434) or
#   docker compose --profile ollama up --build && docker exec -it aegis-ollama ollama pull llama3.1
```

**Admin key:** `ADMIN_BOOTSTRAP_KEY` if set, else generated once to `.aegis_bootstrap_key`/`/app/data/.aegis_bootstrap_key` (not logged). **Rotate after first login.** Don't commit `.env`, `*.db`, `.aegis_bootstrap_key`, `*.log`, `dist`, `node_modules`, `.venv`. Safe config in `.env.example`; `SECRET_KEY=change-me` is rejected in production.

## Use the gateway

```
base URL: http://localhost:8000/v1     auth: Authorization: Bearer sk-aegis-<key>
```
```bash
curl localhost:8000/v1/chat/completions -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  -d '{"model":"local/llama3.1","messages":[{"role":"user","content":"hi"}],"stream":false}'      # stream:true = SSE
curl localhost:8000/v1/embeddings   -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' -d '{"model":"local/nomic-embed-text","input":["hi"]}'
curl localhost:8000/v1/models       -H "Authorization: Bearer $KEY"
```
Any OpenAI SDK: `base_url=.../v1`, `api_key=sk-aegis-...`. **RBAC:** `viewer<auditor<operator<admin`. `/v1/chat/completions` + `/v1/embeddings` require **operator+**. **Routing:** `local/<m>`, `cloud/<m>`, glob policies (`/api/policies`), `local/cloud/auto/cost_aware`, local-first + `max_cost_per_million`, health fallback, `X-Aegis-*` headers, RFC error `{"error":{...}}`. `/docs`.

## Admin / dashboard

Mission Control pages: Overview, **Gateway Keys**, Model Registry, Routing Policies, **AI Copilot**, **Approvals (HITL)**, Audit Ledger, Telemetry, System. Admin API under `/api/*`. **Copilot** `POST /api/copilot/chat` (operator+); privileged tools → HITL tickets; `POST /api/hitl/tickets/{id}/approve|reject {"confirm":true}` (admin); secrets revealed once/admin-only. Keys: `GET/POST /api/keys`, `PATCH/DELETE`, `POST /{id}/rotate`. Registry `POST /api/registry/sync`. 

## Security & FinOps

`sk-aegis-…`, HMAC-SHA256 (no plaintext), RBAC + tool firewall, **prompt-injection**, **PII redact/block**, output screening, loop circuit, safe errors, CORS, security headers, append-only audit, **FinOps RPM + daily USD + cost tracking**, `max_cost_per_million`, **HITL Fernet-encrypted secrets**, no hardcoded secrets, no `dangerouslySetInnerHTML`. `SECRET_KEY` stable required in production.

## Architecture & tests

**[ARCHITECTURE.md](./ARCHITECTURE.md)**. 

```bash
cd backend && .\.venv\Scripts\python.exe -m pytest tests -q                 # 128 passing
.\.venv\Scripts\python.exe -m coverage run -m pytest tests && .\.venv\Scripts\python.exe -m coverage report -m   # ~88%
cd frontend && npx tsc --noEmit && npm run build
```
TDD; immutability; no `any`; no secrets; no stubs. `start.bat` / `start.sh`.
