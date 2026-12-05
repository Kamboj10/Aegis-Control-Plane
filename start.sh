#!/usr/bin/env bash
# One-click start for Aegis-CP (macOS/Linux). Serves everything on http://localhost:8000
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
BACKEND="$ROOT/backend"
FRONTEND="$ROOT/frontend"

echo "=== Aegis-CP ==="

PY="$BACKEND/.venv/bin/python"
if [ ! -x "$PY" ]; then
  echo "Creating backend virtualenv..."
  (python3.12 -m venv "$BACKEND/.venv" 2>/dev/null || python3 -m venv "$BACKEND/.venv")
  "$PY" -m pip install --upgrade pip >/dev/null
  "$PY" -m pip install -r "$BACKEND/requirements.txt"
fi

if [ ! -f "$BACKEND/.env" ]; then
  SECRET="$(python3 -c 'import secrets;print(secrets.token_hex(32))' 2>/dev/null || echo "$(date +%s%N)$RANDOM")"
  ADMIN="sk-aegis-$(python3 -c 'import secrets;print(secrets.token_hex(16))' 2>/dev/null || echo "$RANDOM$RANDOM$RANDOM")"
  cat > "$BACKEND/.env" <<EOF
ENVIRONMENT=development
SECRET_KEY=$SECRET
ADMIN_BOOTSTRAP_KEY=$ADMIN
DATABASE_URL=sqlite+aiosqlite:///./aegis.db
CORS_ORIGINS=http://localhost:8000,http://localhost:5173,http://127.0.0.1:8000
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_DEFAULT_MODEL=gemma3:1b
CLOUD_API_KEY=
REGISTRY_SYNC_ON_STARTUP=true
LOG_LEVEL=INFO
EOF
  echo "Created backend/.env (gitignored)."
  echo ">>> ADMIN KEY (save it!): $ADMIN"
fi

if curl -fsS http://127.0.0.1:11434/api/version >/dev/null 2>&1; then
  echo "Ollama detected."
elif command -v ollama >/dev/null 2>&1; then
  echo "Starting ollama serve..."; (ollama serve >/dev/null 2>&1 &) ; sleep 4 || true
else
  echo "Ollama not running; app starts anyway. Run: ollama serve && ollama pull llama3.1"
fi

if [ ! -f "$FRONTEND/dist/index.html" ]; then
  [ -d "$FRONTEND/node_modules" ] || npm --prefix "$FRONTEND" install --no-audit --no-fund
  npm --prefix "$FRONTEND" run build
fi

echo "Starting Aegis-CP -> http://localhost:8000"
exec "$PY" -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --app-dir "$BACKEND"

