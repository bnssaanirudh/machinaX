<div align="center">

# MachinaSense-X

**Uncertainty-aware industrial condition monitoring, digital twin & human-approved advisory platform**

*Industrial AI that knows when to abstain â€” never guessing on corrupted sensors, never silently falling back to mocks, never actuating physical equipment.*

[![Version](https://img.shields.io/badge/version-v1.0.0--rc4-0f172a?style=flat-square)](docs/FINAL_RELEASE_QUALIFICATION.md)
[![Safety](https://img.shields.io/badge/actuation-DISABLED-b45309?style=flat-square)](docs/V1_SECURITY_REPORT.md)
[![CI](https://img.shields.io/badge/CI-verify%20%7C%20browser--e2e%20%7C%20live--services-15803d?style=flat-square)](.github/workflows/ci.yml)
[![Bandit](https://img.shields.io/badge/Bandit-0%20HIGH%20%7C%200%20MED-15803d?style=flat-square)](docs/V1_SECURITY_REPORT.md)

[Quickstart](docs/PORTFOLIO_QUICKSTART.md) Â· [Distributed](docs/END_TO_END_DISTRIBUTED_VALIDATION.md) Â· [Model Eval (C223)](docs/FINAL_MODEL_EVALUATION.md) Â· [Release Freeze (G22)](docs/FINAL_RELEASE_QUALIFICATION.md) · [RC4 correctness hotfix](docs/RC4_HOTFIX_VALIDATION.md) Â· [Security](docs/V1_SECURITY_REPORT.md) Â· [Interview Guide](docs/PLACEMENT_PROJECT_GUIDE.md) Â· [SLAY HACKS](docs/SLAY_HACKS_SUBMISSION.md)

</div>

---

[Release validation, worker setup and three-minute demo](docs/RELEASE_CHECKPOINT.md) | [Current portfolio handoff](docs/PORTFOLIO_HANDOFF_RC4.md) | [Verified five-hour checkpoint](docs/ENDURANCE_CHECKPOINT_20261224.md)

**Private demo:** see the portfolio handoff for the local three-minute recording and scope. The captured browser E2E screens use a synthetic fixture with real inference; no field data is implied.

## Live Console Screenshots (Captured by Headless Chromium E2E)

| Fleet Overview & Live Observability | Asset Diagnostics (Real Cycle Replay) |
|---|---|
| ![Fleet Overview](artifacts/qualification/qual_20261222_p01b/p01b_01_fleet_live.png) | ![Asset Replay](artifacts/qualification/qual_20261222_p01b/p01b_02_asset_replay.png) |

| Interactive 2D SVG Digital Twin & Counterfactuals | Incident Timeline & Human-Approved CMMS |
|---|---|
| ![Topology Twin](artifacts/qualification/qual_20261222_p01b/p01b_08_topology_twin.png) | ![Incidents CMMS](artifacts/qualification/qual_20261222_p01b/p01b_09_incidents_cmms.png) |

| Sensor Explorer (Export CSV/JSON) | Investigation (L1 Occlusion + Sealed Digest) |
|---|---|
| ![Sensor Explorer](artifacts/qualification/qual_20261222_p01b/p01b_03_sensor_explorer.png) | ![Investigation](artifacts/qualification/qual_20261222_p01b/p01b_04_investigation.png) |

---

## Why MachinaSense-X?

Most predictive-maintenance demos assume clean sensors, output uncalibrated probabilities, and hide backend errors behind mock data. **MachinaSense-X** builds the complete, auditable reliability stack:

- **Shared `v1`/`v2` Diagnostic Core (Zero-Pickle Multi-Bundle):** SHA-256-verified registry serving **`ensemble_uci447@1.0.0`** (active), `xgb_uci447@1.0.0` (pure JSON), and `cnn1d_uci447@1.1.0` (`history`, instant atomic rollback) â€” **zero `.pkl`/`.joblib` files**, `weights_only=True`, batched 17-channel L1 occlusion (`causal_claim=false`), `POST /v2/registry/{promote,rollback}`, and canonical SHA-256-sealed `PredictionRecord`.
- **Safe Read-Only Ingestion & Concurrency:** `ShardedTelemetryDispatcher` (consistent-hash FIFO per `(tenant, asset)`, bounded queues with explicit backpressure), `60 s` hydraulic window contract with watermarks/duplicate rejection, read-only MQTT (`Mosquitto 2.0.20` verified in CI) and OPC-UA loopback adapters.
- **Enterprise Multi-Tenant Platform:** FastAPI (`1.0.0-rc4`) with `scrypt` + DB-revoked JWT RBAC, global-`admin` model governance & audit logs, per-inference shared registry generation sync (`C221`), tenant isolation, sliding-window `429` + `413` caps, `X-Request-ID`, Prometheus `/metrics`, live `/v2/observability/summary`, transactional outbox retry/`DEAD_LETTER`, dual SQLite WAL + PostgreSQL/TimescaleDB (`migrations 001â€“008` with monotonic lease fencing tokens `C222`).
- **11-View React 18 / TypeScript Control Room:** Fleet overview, asset diagnostics, synchronized sensor explorer with CSV/JSON export, fault investigation, persistent alert center, C-MAPSS RUL trajectories, model registry, enterprise admin, Reliability Lab, interactive 2D SVG hydraulic topology twin, and incident/CMMS advisory workflow â€” **zero silent mock fallback**.

---

## Verified Experimental Results (Never Pooled Across Datasets)

### Zero-Pickle Bundle Serving & 5-Fold Blocked CV (`C202`, `C204`, `UCI 447`)
| Bundle / Study | Macro-F1 | Exact Acc | AURC | Cal-Thr Cov | Accepted Exact Err | Direct / +Occ p50 |
|---|---:|---:|---:|---:|---:|---:|
| `cnn1d_uci447@1.1.0` *(history, `550 KB`)* | `0.7616` | `0.4823` | `0.2491` | `50.4%` | `26.06%` *(expl.)* | `14.5 / 17.9 ms` |
| `xgb_uci447@1.0.0` *(pure JSON, `1.87 MB`)* | `0.8760` | **`0.7660`** | `0.0661` | `46.8%` | `1.52%` *(expl.)* | `44.7 / 54.4 ms` |
| **`ensemble_uci447@1.0.0`** *(active, `2.49 MB`)* | **`0.8962`** | `0.7624` | **`0.0641`** | **`52.8%`** | **`1.34%`** *(expl.)* | `46.1 / 63.0 ms` |
| `5-Fold Blocked CV: xgb_238` *(n=2,205, gap=5)* | `0.8897 Â± 0.0329` | `0.6519` | â€” | `27.6%` | `6.37%` *(honest CV)* | â€” |
| `5-Fold Blocked CV: lr_xgb_blend` *(n=2,205, gap=5)* | `0.9081 Â± 0.0351` | `0.7066` | â€” | `40.3%` | `10.52%` *(honest CV)* | â€” |

> **Scientific Honesty:** `1.34â€“1.52%` exact error holds on the single previously-inspected `UCI 447` `test_ids` split; 5-fold stratified 40-cycle-block CV reveals `6.37â€“10.52%` out-of-block error (Fold 2 shift). See [MODEL_PROMOTION_REPORT.md](docs/MODEL_PROMOTION_REPORT.md).

### Additional Verified Studies
- **NASA C-MAPSS Prospective Early Warning (`C173` v2, 2nd-cycle confirm + disjoint `cal_engines` Platt cal):** `FD001` `20/20` detected, median lead `25.0` cycles, **`eng_fa=0.0`, `cyc_fa=0.0`**, Brier `0.02626`; `FD002` `52/52` (`eng_fa=0.0385`); `FD003` `20/20` (`eng_fa=0.0500`); `FD004` `51/51` (`eng_fa=0.0784`). *(Simulated trajectories â€” never conflated with hydraulic cycle-end diagnosis.)*
- **Paderborn Bearings (`31/31`, `CC BY 4.0`, `C111`):** Multimodal `LR` `0.6243` macro-F1 on 8 untouched real bearings (95% CI `[0.247, 0.888]`; honestly discloses failure on 3/8 unseen bearings `K005`, `KA30`, `KI17`).
- **PHM2012/PRONOSTIA (`C113`, 6 train + 11 test):** 3-seed RF score `0.1966` (`0.1734 Â± 0.0265`) vs naive `0.0214`. **NASA IMS (`C114`):** `4/4` failures detected (`FA=0.1477` primary; `0.0` at `1.5Ã—`).

### Performance & Resilience (`C181`, `C183` â€” Windows 11, 12 vCPU, Python 3.12)
- App cold / warm init: **`587.36 ms` / `67.36 ms`** Â· Direct CNN1D: **`p50=13.43 ms` / `p99=29.26 ms`** Â· SQLite WAL: **`338.61 ev/s`**
- HTTP `/v2/fleet/overview` (`0` errors across `640` reqs): `c=1: 35.66 RPS (p99 44.07 ms)` â†’ **`c=16: 301.69 RPS (p99 84.21 ms)`**
- HTTP `/v2/assets/hyd_rig_01/replay-recorded` (`c=4`, `C206`): **`902.1 â†’ 146.0 ms` p50 (`4.4 â†’ 26.39 req/s`, `6.2Ã—` speedup)**; with 180-pt DB write: **`217.5 ms` p50 (`18.01 req/s`)**
- Resilience & multi-process: **`8/8 PASS`** fault-injection suite + **2 separate OS `uvicorn` processes** sharing SQLite WAL (`20/20` dedup, cross-process JWT revocation `401`)

---

## Local Quick Start (No Paid Cloud Required)

First-time users: follow [environment setup](docs/PORTFOLIO_QUICKSTART.md) before running the launcher. Use a fresh Python 3.11/3.12 environment from this checkout.

```powershell
# Windows PowerShell (starts FastAPI + React console with ephemeral SQLite WAL)
$env:MACHINASENSE_DEMO_PASSWORD = Read-Host "Choose a unique local demo password"
.\scripts\demo_start.ps1
```

```bash
# Linux / macOS
read -rs -p "Choose a unique local demo password: " MACHINASENSE_DEMO_PASSWORD; export MACHINASENSE_DEMO_PASSWORD; echo
bash scripts/demo_start.sh
```

Open `http://127.0.0.1:5173` â†’ **Open Console** â†’ **Connect /v2 API** (`tenant_id=demo_org`, `username=demo_admin`, password above). Production Compose: `infra/docker-compose.prod.yml` (verified in remote `live-services` CI).

---

## Latest RC4 evidence

- 5h 12m 3s synthetic application checkpoint: 313 diagnostic cycles, 42,568 persisted readings, 313/313 independently matched prediction digests, five restart boundaries and SQLite integrity OK. [Evidence](docs/ENDURANCE_CHECKPOINT_20261224.md).
- Guarded full-ensemble evaluation (2,205 cycles): 10.22% accepted four-component error at 36.83% coverage. Exploratory 0.70 confidence floor: 0.49% at 18.50% coverage; not deployed. [Full report](docs/RELEASE_CHECKPOINT.md).
- Migration 009 adds durable stream staging and lease-fenced commits, stable PostgreSQL event identity and shared SQL rate limiting. [Correctness hotfix](docs/RC4_HOTFIX_VALIDATION.md).

## Verification & Honest Boundaries
- **Automated CI (`.github/workflows/`):** 3 jobs â€” `verify` (Ruff, mypy, register check, SHA-256 bundle, offline pytest, evidence tamper check, `pip-audit`, non-root Docker builds, Vite build), `browser-e2e` (live Playwright Chromium across all 11 views), and `live-services` (TimescaleDB `001â€“008` + fencing tokens, `pg_dump/pg_restore`, Mosquitto `2.0.20` auth/ACL, hardened slim `Dockerfile.api` 5-service prod Compose boot).
- **Why `v1.0.0-rc4` (not unqualified `v1.0.0`):** `211 DONE / 16 PARTIAL / 1 BLOCKED` across `C01â€“C228`. Physical edge hardware (`C87` `BLOCKED` / `C107`), plant PLC (`C104`), uninterrupted 24h soak (`C108` / `C216` / `C225`), `XJTU-SY` (`C112`), live Kubernetes (`C138` / `C217` / `C225`; hardened slim `Dockerfile.api` 5-service Compose IS remotely verified), authorized cloud staging (`C139`), out-of-block 4-component selective risk (`C223`: `7.28%` err @ `16.19%` cov, worst fold `13.04%`; `cooler 0.56%@97.9%` & `pump 1.41%@100%` pass while `accumulator 6.16%@30.9%` is the bottleneck), and legacy dev/Streamlit `pillow 13.0.0` (`CVE-2026-137940`, **eliminated** from prod Compose `Dockerfile.api`!) remain explicitly tracked. See [FINAL_RELEASE_QUALIFICATION.md](docs/FINAL_RELEASE_QUALIFICATION.md).
- **Safety Posture:** `actuation_enabled=false` Â· `auto_work_order_created=false` Â· `causal_claim=false` Â· Not safety-certified or field-fleet validated.
