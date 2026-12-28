<div align="center">

# MachinaSense-X

**Uncertainty-aware industrial condition monitoring, digital twin & human-approved advisory platform**

*Industrial AI that knows when to abstain — never guessing on corrupted sensors, never silently falling back to mocks, never actuating physical equipment.*

[![Version](https://img.shields.io/badge/version-v1.0.0--rc4-0f172a?style=flat-square)](docs/FINAL_RELEASE_QUALIFICATION.md)
[![Safety](https://img.shields.io/badge/actuation-DISABLED-b45309?style=flat-square)](docs/V1_SECURITY_REPORT.md)
[![CI](https://img.shields.io/badge/CI-verify%20%7C%20browser--e2e%20%7C%20live--services-15803d?style=flat-square)](.github/workflows/ci.yml)
[![Bandit](https://img.shields.io/badge/Bandit-0%20HIGH%20%7C%201%20MED%20(B608%20fixed%20expr)-d97706?style=flat-square)](docs/PORTFOLIO_HANDOFF_RC4.md)

[Quickstart](docs/PORTFOLIO_QUICKSTART.md) · [Judge 2-Min Guide](docs/HACKATHON_JUDGE_QUICKSTART.md) · [Submission Bundle](MachinaSense-X_Silicon_Buildathon_Final/) · [Judge Brief PDF](MachinaSense-X_Silicon_Buildathon_Final/Judge_Brief.pdf) · [Tech Architecture PDF](MachinaSense-X_Silicon_Buildathon_Final/Technical_Architecture.pdf) · [Devpost Buildathon Draft](docs/HACKATHON_DEVPOST_BUILDATHON.md) · [Demo Script](docs/HACKATHON_DEMO_SCRIPT.md) · [Endurance (5h 12m partial)](docs/ENDURANCE_CHECKPOINT_20261224.md) · [Placement Guide](docs/PLACEMENT_PROJECT_GUIDE.md)

</div>

---

## Live Control Room (Captured at 2880×1800, 2× DPR)

| Landing Page (`v1.0.0-rc4`) | Fleet Overview & Live Observability |
|---|---|
| ![Landing Page](artifacts/hackathon_submission/00_landing_page.png) | ![Fleet Overview](artifacts/hackathon_submission/01_fleet_overview.png) |

| Asset Diagnostics (Confidence & Abstention) | Investigation (Ranked Occlusion & Sealed Digest) |
|---|---|
| ![Asset Diagnostics](artifacts/hackathon_submission/02_asset_diagnostics_replay.png) | ![Investigation](artifacts/hackathon_submission/04_fault_investigation.png) |

| Interactive 2D SVG Digital Twin & Counterfactuals | Alert Center & Structured Audit Timeline |
|---|---|
| ![Digital Twin](artifacts/hackathon_submission/09_digital_twin_topology.png) | ![Alert Center](artifacts/hackathon_submission/05_alert_center_audit.png) |

> *Full 12-capture gallery (including Sensor Explorer, RUL, Model Registry, Reliability Lab, Incidents & CMMS, and Mobile `390×844`) is under [`artifacts/hackathon_submission/`](artifacts/hackathon_submission/). Curated Devpost top 6: [`artifacts/hackathon_submission/devpost_top6/`](artifacts/hackathon_submission/devpost_top6/).*

---

## Why MachinaSense-X?

Most predictive-maintenance demos assume clean sensors, output overconfident probabilities, and hide backend errors behind mock data. **MachinaSense-X** builds the complete, auditable reliability stack:

- **Shared `v1`/`v2` Diagnostic Core (Zero-Pickle Multi-Bundle):** SHA-256-verified registry serving **`ensemble_uci447@1.0.0`** (active), `xgb_uci447@1.0.0` (pure JSON), and `cnn1d_uci447@1.1.0` (`history`, instant atomic rollback) — **zero `.pkl`/`.joblib` files**, `weights_only=True`, ranked 17-channel L1 occlusion (`causal_claim=false`), `POST /v2/registry/{promote,rollback}`, and canonical SHA-256-sealed `PredictionRecord`.
- **Durable Distributed Backend (`migrations 001–010`):** FastAPI (`1.0.0-rc4`) with `scrypt` + DB-revoked JWT RBAC, global-`admin` model governance & audit logs, per-inference shared registry generation sync (`C221`), tenant isolation, monotonic lease fencing tokens (`C222`), durable `pending_stream_events` & shared SQL rate limiting (`009`), isolated `demo_sessions` & `demo_session_runs` (`010`), Prometheus `/metrics`, live `/v2/observability/summary`, and dual SQLite WAL + PostgreSQL/TimescaleDB.
- **Incident Command Center + 11 Operational Views (React 18 / TypeScript):** Guided **`00 Command Center`** (4 reproducible scenarios, paired **Forced Argmax vs Selective Trustworthy AI** comparator with `NOT COMPUTABLE` on all-missing input, deterministic local rule-based assistant with `uses_external_llm=false`, digest-verified JSON & HTML-escaped printable report export, discrete 4-policy Recharts scatter plot, and `#console/<tab>` reload persistence) alongside all 11 existing control-room views — **zero silent mock fallback**.

---

## Architecture

```mermaid
flowchart LR
  A[Recorded or synthetic telemetry] --> B[FastAPI /v2 ingestion]
  B --> C[(Raw events & SQL pending rows)]
  C --> D[Lease-fenced stream worker]
  D --> E[Verified model registry & diagnostic service]
  E --> F[Quality checks & selective abstention]
  F --> G[(Fenced diagnostic transaction)]
  G --> H[Alerts, audit & asset state]
  H --> I[React control room & digital twin]
  I --> J[Human-reviewed advisory]
  G --> K[Prometheus & operational metrics]
```

*(Direct UI replay shares the verified diagnostic core and bypasses stream staging; `python -m machinasense.serving.stream_worker` executes the full lease-fenced transactional path.)*

---

## Verified Experimental Results (Error Always Reported With Coverage)

### Guarded 5-Fold Full 3-Model Ensemble (`UCI 447`, `n=2,205`, 40-cycle blocks, `gap=5`)
Each fold refits Logistic Regression, XGBoost, and a 12-epoch `CompactCNN1D` from scratch ([`ensemble_guarded.json`](artifacts/qualification/ensemble_guarded.json) · [`RELEASE_CHECKPOINT.md`](docs/RELEASE_CHECKPOINT.md)):

| Policy | Accepted / 2,205 | 4-Component Errors | Coverage | Accepted Error | Promoted? |
|---|---:|---:|---:|---:|---|
| **Calibration-selected (reference recipe)** | `812` | `83` | **`36.83%`** | **`10.22%`** | Reference |
| LR & XGB agree on all 4 components *(expl.)* | `699` | `65` | `31.70%` | `9.30%` | No |
| Confidence ≥ `0.70` *(expl. post-hoc)* | `408` | `2` | `18.50%` | `0.49%` | No (min fold cov `6.82%`) |
| Confidence ≥ `0.80` *(expl. post-hoc)* | `198` | `0` | `8.98%` | `0.00%` | No (rejects Fold 0) |

- **Verified Partial Endurance Audit (`24–27 Dec 2026`, Separate Runs — Never Summed; `full_24h_qualified=false`):** Immutable `24 Dec` checkpoint **`5 h 12 min 3 s`** (`313` cycles, `42,568` synthetic readings, **`313/313`** digests, `5` restarts, SQLite `ok`, median/peak RSS `106.03 / 337.61 MB`); interrupted `27 Dec` 24h attempt `45 min 6 s` (`46/46` digests); interrupted `27 Dec` 2h attempt `1 h 0 min 2 s` (`61/61` digests). *Partial synthetic `TestClient` runs only — not 24-hour qualified or plant telemetry.* ([Evidence](docs/ENDURANCE_CHECKPOINT_20261224.md) · [Audit JSON](artifacts/qualification/endurance_audit_20261228.json))
- **Matched Runtime Benchmark (`ensemble_uci447@1.0.0`, `RC4`):** `393.38 MB` live server RSS, `0` errors across all 6 configs (`c=4, persist=false`: **`14.58 RPS`, `p50=262.2 ms`**; `c=4, persist=true`: **`11.66 RPS`, `p50=303.3 ms`**). ([JSON](artifacts/qualification/rc4_matched_replay.json))
- **Additional Verified Corpora:** NASA C-MAPSS prospective early warning (`FD001` `20/20`, `eng_fa=0.0`, *simulated*), Paderborn Bearings `31/31` (`LR` `0.6243` macro-F1 on 8 untouched real bearings; fails on 3/8), PHM2012/PRONOSTIA (`RF` score `0.1966` vs `0.0214` naive), NASA IMS (`4/4` failures detected).

---

## Local Quick Start (No Paid Cloud Required)

Follow [PORTFOLIO_QUICKSTART.md](docs/PORTFOLIO_QUICKSTART.md) for clean-venv setup, then launch with a unique local password:

```powershell
# Windows PowerShell
$env:MACHINASENSE_DEMO_PASSWORD = Read-Host "Choose a unique local demo password"
.\scripts\demo_start.ps1
```

```bash
# Linux / macOS
read -rs -p "Choose a unique local demo password: " MACHINASENSE_DEMO_PASSWORD; export MACHINASENSE_DEMO_PASSWORD; echo
bash scripts/demo_start.sh
```

Open `http://127.0.0.1:5173` → **Open Console** → **Connect /v2 API** (`tenant_id=demo_org`, `username=demo_admin`, password above). Production 5-service Compose: `infra/docker-compose.prod.yml` (hardened slim `Dockerfile.api`, zero `pillow`).

---

## Verification & Honest Boundaries
- **Automated CI (`.github/workflows/`):** `verify` (Ruff, mypy on `99` files, `228`-ticket register check, SHA-256 bundles, offline pytest, evidence tamper check, `pip-audit`, Docker builds, Vite build), `browser-e2e` (live Playwright Chromium), `live-services` (TimescaleDB `001–010` + fencing tokens + stream hotfix, `pg_dump/pg_restore`, Mosquitto `2.0.20` auth/ACL, hardened slim 5-service Compose), and disposable `kind` cluster recovery + Trivy audit.
- **Why `v1.0.0-rc4` (not unqualified `v1.0.0`):** `211 DONE / 16 PARTIAL / 1 BLOCKED` across `C01–C228`. Physical edge hardware (`C87` `BLOCKED` / `C107`), plant PLC (`C104`), full 24h soak (`C108` / `C216` / `C225`), `XJTU-SY` (`C112`), persistent production Kubernetes (`C138` / `C217` / `C225`), authorized cloud staging (`C139`), and out-of-block 5% selective-risk target (`10.22%` @ `36.83%` cov on guarded full ensemble) remain open.
- **Security Findings (Disclosed, Never Suppressed):** `pip-audit` shows unpatched transitive `pillow 13.0.0` (`CVE-2026-137940`, absent from `Dockerfile.api`). Bandit shows `0 HIGH / 1 MEDIUM` (`B608` in `stream_worker.py:58`, fixed internal SQL expression, parameter-bound values) `/ 14 LOW`. Disposable-cluster Trivy scan (`51527291133`) reported `53 HIGH` (`16` distinct CVEs), `0 CRITICAL`, none with upstream fixed versions.
- **Local demonstration boundary:** Command Center scenario mutation is limited to the seeded local SQLite demo rig. Do not connect the demo launcher to an operational database; the launcher uses `artifacts/demo_v05.db` and requires a unique local password.
- **Safety Posture:** `actuation_enabled=false` · `auto_work_order_created=false` · `causal_claim=false` · Not safety-certified or field-fleet validated.
