# MachinaSense-X (`v0.4.0-rc1`)

Reproducible, production-oriented, uncertainty-aware industrial condition monitoring, multi-asset fleet intelligence, read-only industrial connectivity, longitudinal prognostics, and **Reliability Lab** platform.

> **Safety, Advisory & Qualification Notice**
>
> - **Cycle-end diagnosis is NOT early warning.** Hydraulic predictions reflect completed 60-second cycles. Genuine prospective early warning (`ProspectiveEarlyWarningMonitor`, post-`C156` bug fix) is evaluated strictly on longitudinal failure trajectories (NASA C-MAPSS).
> - **Read-only & operator advisory only.** `actuation_enabled=false` across API, MQTT (`paho-mqtt`), OPC-UA (`asyncua`), DB constraints (`CHECK(read_only=1)`), and CMMS exports (`auto_work_order_created=false`).
> - **Never pool cross-dataset metrics.** Real lab test-rig corpora (UCI Hydraulic 447, CWRU 12 kHz, full IEEE PHM 2012/PRONOSTIA, all 31/31 Paderborn `CC BY 4.0`, official NASA IMS `9,464` snapshots), synthetic tabular (AI4I 2020), and simulated trajectories (official SHA-256 verified NASA C-MAPSS) are reported separately.
> - **License & confidentiality:** Provisional private research repository (`All Rights Reserved`). Confidential IP dossiers (`docs/IP_EVIDENCE_DOSSIER*.md`) remain strictly local and are excluded from public `origin/main`.
> - **Qualification status (`156 DONE / 13 PARTIAL / 1 BLOCKED` across `C01–C170`):** Local software, clean-clone verified `cnn1d_uci447@1.1.0` bundle, `17/17` live headless Chromium Playwright E2E (`09 Reliability Lab` included), `G16` & `G17` PASS (local & browser E2E), remote Live Services CI on `4bd5b01` ([`51116985765`](https://github.com/bnssaanirudh/machinaX/actions/runs/51116985765), 9/9 PASS), and historical soak preflights (`60s`, `900.4s`, `180s Z13`) are verified. Standard CI (`51116985958`) flagged unpatched transitive `pillow 13.0.0` `CVE-2026-137940` (`fix_versions=[]`); `ci.yml` tracks an explicit single-CVE warning exception (`review-by 2027-01-31`). Kubernetes live runtime, physical PLC/ARM64/Jetson hardware, 24-hour soak, `XJTU-SY`, live cloud staging, and industrial field validation remain explicitly `PARTIAL` / `BLOCKED`.

## Repository Layout

```text
frontend/                      React 18 + TypeScript + Vite + Recharts Fleet Dashboard (8 views)
app/dashboard.py               Preserved Streamlit Diagnostic & Research Console
src/machinasense/
  data/                        UCI 447, AI4I, C-MAPSS, CWRU, Paderborn/XJTU-SY/PHM2012/IMS adapters
  features/                    Train-only scaling, 238 stats, QualityMonitor
  models/                      Classical, 1D-CNN, GRU, TCN, Fusion, InceptionTime, Transformer, PatchMAE, AdaptiveReliability
  calibration/                 Regularized temp scaling, conformal prediction, selective UNKNOWN gate
  prognostics/                 Longitudinal causal early-warning & hazard monitor (C119)
  robustness/                  12-mode corruptions, drift detector, 5-state FSM, red-team suite
  replay/                      Read-only MQTT, OPC-UA, unified v2 envelope, IndustrialGateway
  edge/                        Hardware qualification & offline-first SQLite sync agent
  digital_twin/                Measured vs simulated DigitalTwinAsset & FleetSimConfig simulator
  integrations/                Human-reviewed EAM/CMMS advisory export contract
  governance/                  Human-approved model lifecycle state machine
  storage/                     WAL SQLite audit/outbox + multi-tenant PlatformRepository
  serving/                     FastAPI v1 (advisory) + v2 (multi-tenant JWT/RBAC/Prometheus)
migrations/postgres/           Vanilla PostgreSQL + TimescaleDB hypertable/retention migrations
infra/                         Mosquitto ACL/Compose, Prod Compose, K8s HPA, Observability, Staging
schemas/                       Versioned JSON schemas (v1 core + TelemetryEnvelopeV2 + CMMS v1)
scripts/                       Training, research, ONNX, hardware qual, soak, CI & verification CLIs
docs/                          Audits, protocol, model/dataset cards, threat model v2, runbooks
artifacts/                     Verified runs, gates G1-G15, benchmarks, SBOM, Bandit, UI screenshots
```

## Quick Start

```powershell
# Python local CI parity (ruff, mypy, register validation, offline pytest, evidence verifier, pip-audit)
.venv/Scripts/python.exe scripts/run_local_ci.py

# React 18 / TypeScript / Vite enterprise frontend (http://127.0.0.1:5173)
cd frontend && npm install && npm run dev

# Streamlit research console (http://127.0.0.1:8501)
.venv/Scripts/streamlit.exe run app/dashboard.py

# Local containerized stack (API v1 serving cnn1d_uci447@1.1.0 + Streamlit)
docker compose up -d --wait
```

See [docs/TASK_REGISTER.md](docs/TASK_REGISTER.md), [docs/ARCHITECTURE_V2.md](docs/ARCHITECTURE_V2.md), [docs/RELEASE_NOTES_V0_2_0.md](docs/RELEASE_NOTES_V0_2_0.md), and [artifacts/gates/G15.md](artifacts/gates/G15.md).
