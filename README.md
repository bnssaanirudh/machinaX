<div align="center">

# MachinaSense-X

**Uncertainty-aware industrial condition monitoring, digital twin & human-approved advisory platform**

*Industrial AI that knows when to abstain — never guessing on corrupted sensors, never silently falling back to mocks, never actuating physical equipment.*

[![Version](https://img.shields.io/badge/version-v1.0.0--rc1-0f172a?style=flat-square)](docs/V1_RELEASE_REPORT.md)
[![Safety](https://img.shields.io/badge/actuation-DISABLED-b45309?style=flat-square)](docs/V1_SECURITY_REPORT.md)
[![CI](https://img.shields.io/badge/CI-verify%20%7C%20browser--e2e%20%7C%20live--services-15803d?style=flat-square)](.github/workflows/ci.yml)
[![Bandit](https://img.shields.io/badge/Bandit-0%20HIGH%20%7C%200%20MED-15803d?style=flat-square)](docs/V1_SECURITY_REPORT.md)

[Architecture](docs/V1_ARCHITECTURE.md) · [Benchmarks](docs/V1_BENCHMARK_REPORT.md) · [Security](docs/V1_SECURITY_REPORT.md) · [Placement Guide](docs/PLACEMENT_ENGINEERING_GUIDE.md) · [Interview Q&A (80)](docs/TECHNICAL_INTERVIEW_GUIDE.md) · [SLAY HACKS Kit](docs/SLAY_HACKS_SUBMISSION.md)

</div>

---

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

- **Shared `v1`/`v2` Diagnostic Core:** SHA-256-verified model bundle (`cnn1d_uci447@1.1.0`, `weights_only=True`, cross-platform `.gitattributes -text`), train-only scaling, disjoint calibration-set temperature scaling, drift gating (`NORMAL | WATCH | DEGRADED | UNKNOWN`), 17-channel L1 occlusion (`causal_claim=false`), and canonical SHA-256-sealed `PredictionRecord`.
- **Safe Read-Only Ingestion & Concurrency:** `ShardedTelemetryDispatcher` (consistent-hash FIFO per `(tenant, asset)`, bounded queues with explicit backpressure), `60 s` hydraulic window contract with watermarks/duplicate rejection, read-only MQTT (`Mosquitto 2.0.20` verified in CI) and OPC-UA loopback adapters.
- **Enterprise Multi-Tenant Platform:** FastAPI (`1.0.0-rc1`) with `scrypt` + DB-revoked JWT RBAC, tenant isolation, sliding-window `429` + `413` caps, `X-Request-ID`, Prometheus `/metrics`, live `/v2/observability/summary`, transactional outbox retry/`DEAD_LETTER`, dual SQLite WAL + PostgreSQL/TimescaleDB (`migrations 001–006`).
- **11-View React 18 / TypeScript Control Room:** Fleet overview, asset diagnostics, synchronized sensor explorer with CSV/JSON export, fault investigation, persistent alert center, C-MAPSS RUL trajectories, model registry, enterprise admin, Reliability Lab, interactive 2D SVG hydraulic topology twin, and incident/CMMS advisory workflow — **zero silent mock fallback**.

---

## Verified Experimental Results (Never Pooled Across Datasets)

### Selective Classification & `<=5%` Error Study (`UCI 447`, `C185`, `cal`-only thresholds)
| Model | Macro-F1 | Exact 4-Comp Acc | Mean ECE | AURC | Test Cov (`cal <=5%` thr) | Test Exact Error |
|---|---:|---:|---:|---:|---:|---:|
| `cnn1d_uci447@1.1.0` *(active HTTP bundle)* | `0.7173` | `0.4787` | `0.1008` | `0.2611` | `29.8%` | `9.52%` |
| `logistic_regression_238_temp` | `0.8042` | `0.6489` | `0.0483` | `0.1737` | `35.5%` | `7.00%` |
| `xgboost_238_temp` | `0.8760` | `0.7660` | `0.0459` | `0.0661` | `46.8%` | **`1.52%`** |
| `calibrated_ensemble_lr_xgb_cnn` | **`0.8840`** | `0.7411` | `0.0817` | `0.0729` | **`51.1%`** | **`1.39%`** |

### Additional Verified Studies
- **NASA C-MAPSS Prospective Early Warning (`C173` v2, 2nd-cycle confirm + disjoint `cal_engines` Platt cal):** `FD001` `20/20` detected, median lead `25.0` cycles, **`eng_fa=0.0`, `cyc_fa=0.0`**, Brier `0.02626`; `FD002` `52/52` (`eng_fa=0.0385`); `FD003` `20/20` (`eng_fa=0.0500`); `FD004` `51/51` (`eng_fa=0.0784`). *(Simulated trajectories — never conflated with hydraulic cycle-end diagnosis.)*
- **Paderborn Bearings (`31/31`, `CC BY 4.0`, `C111`):** Multimodal `LR` `0.6243` macro-F1 on 8 untouched real bearings (95% CI `[0.247, 0.888]`; honestly discloses failure on 3/8 unseen bearings `K005`, `KA30`, `KI17`).
- **PHM2012/PRONOSTIA (`C113`, 6 train + 11 test):** 3-seed RF score `0.1966` (`0.1734 ± 0.0265`) vs naive `0.0214`. **NASA IMS (`C114`):** `4/4` failures detected (`FA=0.1477` primary; `0.0` at `1.5×`).

### Performance & Resilience (`C181`, `C183` — Windows 11, 12 vCPU, Python 3.12)
- App cold / warm init: **`587.36 ms` / `67.36 ms`** · Direct CNN1D: **`p50=13.43 ms` / `p99=29.26 ms`** · SQLite WAL: **`338.61 ev/s`**
- HTTP `/v2/fleet/overview` (`0` errors across `640` reqs): `c=1: 35.66 RPS (p99 44.07 ms)` → **`c=16: 301.69 RPS (p99 84.21 ms)`**
- Resilience fault-injection suite: **`8/8 PASS`** (DB outage `503 → 200` in `12.98 ms`, corrupt `best.pt` fail-closed, all-missing `UNKNOWN`, outbox `DEAD_LETTER`, FIFO + backpressure, restart recovery `622.43 ms`, `429`/`413`).

---

## 3-Minute Quick Start (Zero Paid Cloud / Multi-GB Downloads Required)

```powershell
# Windows PowerShell (starts FastAPI + React console with ephemeral SQLite WAL)
$env:MACHINASENSE_DEMO_PASSWORD = "ChangeMe!LocalDemo2026"
.\scripts\demo_start.ps1
```

```bash
# Linux / macOS
export MACHINASENSE_DEMO_PASSWORD="ChangeMe!LocalDemo2026"
bash scripts/demo_start.sh
```

Open `http://127.0.0.1:5173` → **Open Console** → **Connect /v2 API** (`tenant_id=demo_org`, `username=demo_admin`, password above). Production Compose: `infra/docker-compose.prod.yml` (verified in remote `live-services` CI).

---

## Verification & Honest Boundaries
- **Automated CI (`.github/workflows/`):** 3 jobs — `verify` (Ruff, mypy, register check, SHA-256 bundle, offline pytest, evidence tamper check, `pip-audit`, non-root Docker build, Vite build), `browser-e2e` (live Playwright Chromium across all 11 views), and `live-services` (TimescaleDB `001–006`, `pg_dump/pg_restore`, Mosquitto `2.0.20` auth/ACL, 5-service prod Compose boot).
- **Why `v1.0.0-rc1` (not unqualified `v1.0.0`):** Physical edge hardware (`C87` `BLOCKED` / `C107`), plant PLC (`C104`), uninterrupted 24h soak (`C108`), `XJTU-SY` (`C112`), live Kubernetes (`C138`), authorized cloud staging (`C139`), online `cnn1d_uci447@1.1.0` vs offline ensemble swap (`C185`), and unpatched transitive `pillow 13.0.0` (`CVE-2026-137940`, `fix_versions=[]`, never imported in app code, `review-by 2027-01-31`) remain explicitly tracked. See [V1_KNOWN_LIMITATIONS.md](docs/V1_KNOWN_LIMITATIONS.md).
- **Safety Posture:** `actuation_enabled=false` · `auto_work_order_created=false` · `causal_claim=false` · Not safety-certified or field-fleet validated.
