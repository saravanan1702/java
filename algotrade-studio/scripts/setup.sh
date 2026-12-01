#!/usr/bin/env bash
# One-time setup for Linux / macOS / Git-Bash: backend venv, dependencies, .env secrets, frontend deps.
set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-}"
if [ -z "$PYTHON" ]; then
  for candidate in python3.13 python3.12 python3 python; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)'; then
      PYTHON="$candidate"; break
    fi
  done
fi
[ -n "$PYTHON" ] || { echo "Python 3.12+ is required (set PYTHON=/path/to/python)"; exit 1; }
command -v node >/dev/null 2>&1 || { echo "Node.js 20+ is required"; exit 1; }
echo "Using $($PYTHON --version) and node $(node --version)"

if [ ! -d backend/.venv ]; then "$PYTHON" -m venv backend/.venv; fi
VENV_PY="backend/.venv/bin/python"
[ -x "$VENV_PY" ] || VENV_PY="backend/.venv/Scripts/python.exe"   # Git-Bash on Windows
"$VENV_PY" -m pip install --quiet --upgrade pip
"$VENV_PY" -m pip install --quiet -r backend/requirements-dev.txt
"$VENV_PY" scripts/gen_env.py

(cd frontend && npm install --no-audit --no-fund)
echo
echo "Setup complete. Start everything with:  scripts/dev.sh"
