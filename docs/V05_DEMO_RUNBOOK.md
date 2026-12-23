# MachinaSense-X v0.5 Three-Minute Hackathon & Recruiter Demo Runbook

> **No Multi-GB Downloads Required:** Ships with the SHA-256-verified `cnn1d_uci447@1.1.0` checkpoint (`556 KB`) and falls back transparently to an explicit `synthetic_fixture` cycle when `data/raw/uci_hydraulic_447/` is absent.

## One-Command Startup
- **Windows (PowerShell):** `.\scripts\demo_start.ps1` (pass `-ResetDemo` for clean DB)
- **Linux / macOS:** `./scripts/demo_start.sh` (pass `--reset` for clean DB)
- **Default local demo credentials:** Tenant `demo_org` · User `demo_admin` · Password `$env:MACHINASENSE_DEMO_PASSWORD` (default `MachinaDemo!2026` **for local demo only**; production fails closed if unset).

## 3-Minute Guided Operator Journey
1. **Landing & Safety Gate (`0:00–0:20`):** Open `http://127.0.0.1:5173`, drag sensor dropout on the interactive Safety Gate, click **Open Console**, and sign in via **Connect /v2 API**.
2. **Fleet Overview & Asset Replay (`0:20–0:55`):** Search/filter `hyd_rig_01` in **01 Fleet Overview** → open **02 Asset Diagnostics** → click **Replay Real Cycle** (real `cnn1d_uci447@1.1.0` inference, SHA-256 sealed digest, persisted telemetry & digital-twin sync). Then click **Test All-Missing** → verify **`UNKNOWN`** abstention + auto-created alert & incident!
3. **Sensor Explorer & Occlusion Investigation (`0:55–1:35`):** Open **03 Sensor Explorer** (scrub real persisted points, export CSV/JSON). Open **04 Investigation** → select the clean cycle → show real 17-channel mask occlusion bars (`non-causal`) + save label-separated **Operator Feedback**.
4. **Reliability Lab (`1:35–2:05`):** Open **09 Reliability Lab** → click **Run 6-Mode Sweep** → highlight how `all_missing` triggers `100%` abstention while high noise/bias exposes confidence-only blind spots caught by **Train-Reference Covariate Drift**.
5. **Interactive SVG Twin & Counterfactual Lab (`2:05–2:35`):** Open **10 Topology & Twin** → click **VALVE** / **COOLER** / **PUMP** / **ACCUMULATOR** to inspect measured state → enable **Network Interruption** & click **Run Backend Simulation** → verify baseline vs scenario table (`simulated`, never overwrites measured state!).
6. **Incident Approval & Sign Out (`2:35–3:00`):** Open **11 Incidents & CMMS** → log a maintenance note → click **Approve & CMMS** (exports SHA-256 advisory JSON with `auto_work_order_created=false`) → press **`F5`**, confirm persistence → click **Sign Out & Revoke**.
