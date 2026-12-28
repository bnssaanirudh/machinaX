#!/usr/bin/env bash
set -euo pipefail

API_PORT="${API_PORT:-8000}"
UI_PORT="${UI_PORT:-5173}"
if [[ -n "${MACHINASENSE_DATABASE_URL:-}" ]]; then
  echo "Refusing demo startup with an inherited database URL. Unset MACHINASENSE_DATABASE_URL first." >&2
  exit 1
fi
: "${MACHINASENSE_DEMO_PASSWORD:?Set a unique local demo password before launching.}"
if [[ "${1:-}" == "--reset" ]]; then
  rm -f artifacts/demo_v05.db artifacts/demo_v05.db-wal artifacts/demo_v05.db-shm
  echo "Reset artifacts/demo_v05.db"
fi

export MACHINASENSE_ENV=local
export MACHINASENSE_JWT_SECRET="${MACHINASENSE_JWT_SECRET:-local-demo-only-secret-change-in-prod-32b!}"
export MACHINASENSE_SEED_DEMO=1
export MACHINASENSE_DEMO_PASSWORD
export VITE_API_PROXY_TARGET="http://127.0.0.1:${API_PORT}"

echo "1) Starting MachinaSense-X v1.0.0-rc4 API on http://127.0.0.1:${API_PORT} (demo_org / demo_admin)..."
.venv/bin/uvicorn machinasense.serving.platform_api:create_platform_app_from_env --factory --host 127.0.0.1 --port "${API_PORT}" &
API_PID=$!
trap 'kill "${API_PID}" 2>/dev/null || true' EXIT

echo "2) Starting React Command Center on http://127.0.0.1:${UI_PORT}..."
cd frontend
[[ -d node_modules ]] || npm ci
./node_modules/.bin/vite --host 127.0.0.1 --port "${UI_PORT}" --strictPort
