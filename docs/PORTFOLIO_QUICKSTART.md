# Portfolio Quickstart â€” MachinaSense-X `v1.0.0-rc4` (`C227`)

Run the full FastAPI + React 18 control room locally in under 3 minutes with zero paid cloud accounts, zero Kubernetes setup, and zero multi-GB downloads.

## 1. One-Command Local Demo
### Windows (PowerShell)
```powershell
$env:MACHINASENSE_DEMO_PASSWORD = Read-Host "Choose a unique local demo password"
.\scripts\demo_start.ps1
```

### Linux / macOS
```bash
read -rs -p "Choose a unique local demo password: " MACHINASENSE_DEMO_PASSWORD; export MACHINASENSE_DEMO_PASSWORD; echo
bash scripts/demo_start.sh
```

Open `http://127.0.0.1:5173` â†’ **Open Console** â†’ **Connect /v2 API**:
- **Tenant ID:** `demo_org`
- **Username:** `demo_admin`
- **Password:** value of `MACHINASENSE_DEMO_PASSWORD`

## 2. 5-Minute Walkthrough (Recruiter / Interviewer Path)
1. **Fleet Overview (`01`):** Inspect live tenant-scoped assets, observability KPIs, and active model (`ensemble_uci447@1.0.0`).
2. **Asset Diagnostics (`02`):** Click **Replay Real Cycle** for genuine inference + SHA-256 sealed digest (clean checkout may use a clearly labeled synthetic fixture); click **Test All-Missing** to verify safe `UNKNOWN` abstention + advisory alert creation.
3. **Sensor Explorer (`03`):** Toggle channels (`EPS1`, `PS1`, `TS1`, `VS1`), scrub playback, and export JSON/CSV.
4. **Investigation (`04`):** Inspect 17-channel L1 occlusion sensitivity (`causal_claim=false`), `registry_generation`, and submit operator feedback.
5. **Alert Center (`05`):** Acknowledge an alert with assignee/note, press **F5** to verify session + SQLite WAL persistence, check audit history.
6. **Topology Twin (`10`) & Incidents (`11`):** Run counterfactual sensor faults on the 2D SVG hydraulic rig and review human-approved CMMS advisories.

## 3. Production 5-Service Compose (Linux / Docker Desktop)
```bash
docker compose -f infra/docker-compose.prod.yml config --quiet
docker compose -f infra/docker-compose.prod.yml up -d --build --wait
```
Runs TimescaleDB (`2.17.2-pg16`, migrations `001`â€“`008`), hardened slim **`Dockerfile.api`** (zero `pillow`, `read_only: true`, `cap_drop: [ALL]`), Mosquitto (`2.0.20`), Prometheus, and Grafana.

For offline review, see the privately retained recording described in [portfolio handoff](PORTFOLIO_HANDOFF_RC4.md).

## 4. Verification Commands
```bash
.venv/bin/python scripts/register_tool.py validate
.venv/bin/python scripts/verify_registry_bundle.py
.venv/bin/python -m pytest -m "not real_data and not network" -q
```
