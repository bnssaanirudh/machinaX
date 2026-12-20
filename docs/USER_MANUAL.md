# MachinaSense-X Operator & Developer User Manual (v0.2.0)

## 1. Safety & Operational Notice
MachinaSense-X is strictly **read-only and operator-advisory only** (`actuation_enabled=false`).
- Cycle-end hydraulic diagnosis describes the completed 60-second cycle; it is **not** early failure warning.
- `UNKNOWN` indicates insufficient sensor quality or calibrated confidence and must be investigated by a human operator rather than overridden automatically.
- All simulated telemetry, digital-twin projections, AI4I rows, and C-MAPSS engine runs are explicitly labeled and must never be treated as field measurements.

## 2. Launching the Interfaces
- **Streamlit Research & Diagnostic Console:** `.venv/Scripts/streamlit.exe run app/dashboard.py` (port `8501`)
- **React Enterprise Fleet Frontend:** `cd frontend && npm install && npm run dev` (port `5173`, proxies `/v1`, `/v2`, `/health`, `/metrics` to `:8000`)
- **API v1 (Advisory Bundle):** `uvicorn machinasense.serving.entrypoint:app --host 127.0.0.1 --port 8000`
- **API v2 (Multi-Tenant Platform):** `uvicorn "machinasense.serving.platform_api:create_platform_app" --factory --host 127.0.0.1 --port 8000` (set `MACHINASENSE_JWT_SECRET` and `MACHINASENSE_DEMO_PASSWORD` in env; never commit secrets)
- **Containerized Stack:** `docker compose up -d --wait` (local demo) or `docker compose -f infra/docker-compose.prod.yml up -d --wait` (production profile with Postgres/TimescaleDB, Mosquitto, Prometheus, Grafana).

## 3. Running Verification & Benchmarks
- Offline CI parity: `.venv/Scripts/python.exe scripts/run_local_ci.py`
- Phase XI connectivity tests: `.venv/Scripts/python.exe -m pytest tests/integration/test_phase11_connectivity.py -v`
- Phase XIV/XV platform tests: `.venv/Scripts/python.exe -m pytest tests/integration/test_phase14_15_platform.py -v`
- Hardware qualification: `.venv/Scripts/python.exe scripts/hw_qualify.py --target industrial_x86`
- Real-cycle API smoke check: `.venv/Scripts/python.exe scripts/smoke_docker.py --local-asgi` (or drop `--local-asgi` when Docker Desktop is running)
- Security scan & SBOM: `.venv/Scripts/python.exe -m bandit -r src/machinasense -ll`

## 4. Roles & Permissions (v2 API)
- `viewer`: read-only fleet/telemetry/alerts/models within own tenant.
- `operator`: acknowledge/resolve alerts, ingest telemetry, run fleet simulator.
- `reliability_engineer`: human-reviewed CMMS advisory exports & model governance validation/approval.
- `org_admin`: tenant users & read-only device registration.
- `admin`: global organization management (cross-tenant access strictly audited).
