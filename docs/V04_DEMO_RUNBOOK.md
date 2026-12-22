# MachinaSense-X v0.4 Demo & Startup Runbook

> **Safety Notice:** Strictly read-only (`actuation_enabled=false`). Cycle-end hydraulic diagnosis is NOT early warning. Never commit real secrets or passwords.

## Windows (PowerShell)
```powershell
# 1. Start v2 Enterprise Platform API (loads verified cnn1d_uci447@1.1.0 bundle automatically)
$env:MACHINASENSE_ENV = "local"
$env:MACHINASENSE_JWT_SECRET = "local-dev-secret-change-me-32-bytes-minimum!"
$env:MACHINASENSE_SEED_DEMO = "1"
$env:MACHINASENSE_DEMO_PASSWORD = "LocalDemoUser!2026"
.venv/Scripts/uvicorn.exe machinasense.serving.platform_api:create_platform_app_from_env --factory --host 127.0.0.1 --port 8000

# 2. (New terminal) Start React 18 / TS / Vite Command Center (proxies /v2 -> :8000)
cd frontend
npm ci
npm run dev
```

## Linux / macOS (Bash)
```bash
# 1. Start v2 Enterprise Platform API
MACHINASENSE_ENV=local \
MACHINASENSE_JWT_SECRET="local-dev-secret-change-me-32-bytes-minimum!" \
MACHINASENSE_SEED_DEMO=1 \
MACHINASENSE_DEMO_PASSWORD="LocalDemoUser!2026" \
.venv/bin/uvicorn machinasense.serving.platform_api:create_platform_app_from_env --factory --host 127.0.0.1 --port 8000

# 2. (New terminal) Start React Command Center
cd frontend && npm ci && npm run dev
```

## 5-Minute Golden-Path Demo Walkthrough
1. Open `http://127.0.0.1:5173` → explore cinematic landing page & interactive 17-ch Safety Gate playground → click **Open Console**.
2. Click **Connect /v2 API** → Tenant `demo_org`, User `demo_admin`, password matching `$MACHINASENSE_DEMO_PASSWORD`.
3. **01 Fleet Overview:** Search/filter/sort real tenant-scoped assets → click **Inspect** on `hyd_rig_01`.
4. **02 Asset Diagnostics:** Click **Replay Real Cycle** (executes real `cnn1d_uci447@1.1.0` inference on a held-out UCI 447 test cycle, persists diagnostic, updates status). Then click **Test All-Missing** → verify mandatory `UNKNOWN` abstention & created advisory alert.
5. **03 Sensor Explorer:** Scrub real persisted backend telemetry (gaps visible with `connectNulls=false`), press **Play**, export **CSV/JSON**.
6. **04 Investigation:** Inspect real computed 17-channel mask occlusion sensitivity (`causal_claim=false`) and SHA-256 sealed digest.
7. **05 Alert Center:** Enter assignee + review note → click **ACK** → refresh browser (`F5`) → confirm JWT survives in `sessionStorage` and alert stays `ACKNOWLEDGED` with persistent `alert_audit_log` trail!
8. **06 RUL & Prognostics:** Toggle **Retrospective GT** on the real `FD001` simulated trajectory; inspect PHM2012 real bearing RUL table.
9. Click **Sign Out & Revoke** → confirms server-side JWT revocation (`POST /v2/auth/logout`).

## Production Container Stack (Docker Compose)
```bash
# Inject real POSTGRES_PASSWORD, MACHINASENSE_JWT_SECRET (>=32B), GRAFANA_ADMIN_PASSWORD, MOSQUITTO_PASSWORDS_FILE
docker compose -f infra/docker-compose.prod.yml up -d --build --wait
```
