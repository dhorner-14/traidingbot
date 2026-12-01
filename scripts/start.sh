#!/usr/bin/env bash
# Arranque en un comando (WP-23). Crea el entorno si falta, compila la interfaz y levanta el backend, que sirve
# también la interfaz en http://127.0.0.1:8000.
#   ./scripts/start.sh                # bot Paper real (necesita .env con API_KEY y Ollama local)
#   DEMO_MODE=1 ./scripts/start.sh    # demo sin claves, sin MEXC y sin Ollama (o: make demo)
set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PYTHON:-python3}"
command -v "$PY" >/dev/null 2>&1 || PY=python
if [ ! -d .venv ]; then
  echo "[..] Creando entorno .venv"
  "$PY" -m venv .venv
fi
if [ -x .venv/bin/python ]; then VPY=.venv/bin/python; else VPY=.venv/Scripts/python; fi
"$VPY" -m pip install -q -r backend/requirements.txt

if [ ! -f frontend/dist/index.html ] || [ "${REBUILD_UI:-0}" = "1" ]; then
  echo "[..] Compilando la interfaz"
  (cd frontend && { [ -d node_modules ] || npm ci; } && npm run build)
fi

echo "[ok] Abre http://127.0.0.1:8000  (modo demo: ${DEMO_MODE:-0})"
cd backend
exec "../$VPY" -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port "${PORT:-8000}"
