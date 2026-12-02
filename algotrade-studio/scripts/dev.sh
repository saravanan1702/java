#!/usr/bin/env bash
# Start the backend (http://127.0.0.1:8000) and the frontend (http://localhost:3000). Ctrl+C stops both.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] || { echo ".env missing - run scripts/setup.sh first"; exit 1; }
VENV_PY="backend/.venv/bin/python"
[ -x "$VENV_PY" ] || VENV_PY="backend/.venv/Scripts/python.exe"

(cd backend && "../$VENV_PY" -m uvicorn app.main:app_factory --factory --reload --host 127.0.0.1 --port 8000) &
BACKEND=$!
(cd frontend && npm run dev) &
FRONTEND=$!
trap 'kill $BACKEND $FRONTEND 2>/dev/null || true' EXIT INT TERM
echo "Open http://localhost:3000"
wait
