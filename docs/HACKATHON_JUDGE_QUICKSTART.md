# MachinaSense-X — Judge Quickstart (2-Minute Local Demo)

No paid cloud, no Kubernetes, and no external API keys required.

## 1. Start Locally (One Command)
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

Open **`http://127.0.0.1:5173`** (API health check: `http://127.0.0.1:8000/health`). First-time setup: [Portfolio Quickstart](PORTFOLIO_QUICKSTART.md). The launcher uses a dedicated local SQLite file `artifacts/demo_v05.db`. Unset any inherited `MACHINASENSE_DATABASE_URL` before starting; scenario mutation is restricted to the seeded demo rig `demo_org/hyd_rig_01`, never an operational tenant/asset.

## 2. Run the 2-Minute Incident Demo
1. Click **`Run Incident Demo`** on the Landing Page.
2. Click **`Connect /v2 API`**, sign in with `tenant_id=demo_org`, `username=demo_admin`, and your local password above.
3. Click **`Run Scenario`** (`Baseline Reference Window`) — executes real `ensemble_uci447@1.0.0` inference and compares **`Forced Argmax`** vs **`Selective Policy`**.
4. Click **`All Missing`** — proves deliberate **`⊘ UNKNOWN`** abstention and **`NOT COMPUTABLE (INSUFFICIENT_VALID_SENSORS)`** (no fabricated probabilities!).
5. Click **`Why UNKNOWN?`** in the **Evidence-Grounded Assistant** (`rule-based · local · no LLM`).
6. Scroll to **Research Risk / Coverage Explorer** and switch between all 4 discrete immutable `ensemble_guarded.json` policies (`n=2,205`).
7. Click **`Printable Report`** or **`JSON`** to export the digest-verified report (`actuation_enabled=false`, `auto_work_order_created=false`).
8. Click any deep-link pill (`04 Investigation →`, `10 Twin →`, `11 Incidents →`) to explore the 11 full operational views.

## 3. Troubleshooting
- **Missing UCI 447 raw files:** The app explicitly labels inputs as `synthetic_fixture` — never silently disguised as real lab data.
- **Permission denied (`403`):** Only `operator`+ roles in the seeded local SQLite demo tenant can create, run or reset sessions on the reserved `hyd_rig_01` asset. Production/PostgreSQL and any other rig/tenant cannot run scenarios. Authorized viewers may inspect existing tenant-scoped evidence, research and reports.
- **Reset demo:** Click **`Reset Session`** — clears only that demo session's run links; historical records remain preserved.
