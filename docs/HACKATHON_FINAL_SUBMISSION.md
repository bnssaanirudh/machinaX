# MachinaSense-X — Final Hackathon Submission Package (`v1.0.0-rc4`)

> **Status:** Draft submission package — **not automatically submitted to Devpost**. Owner must confirm organizer eligibility rules, deadline, and permission for repository/demo sharing before submitting.

---

## Project Title & Tagline

- **Title:** MachinaSense-X
- **Tagline:** *Industrial AI that knows when to abstain — uncertainty-aware condition monitoring, digital twin, and human-approved maintenance advisories.*

---

## 60-Second Elevator Pitch

> Most industrial AI demos assume clean sensors, output overconfident predictions, and hide backend errors behind mock data. On a real factory floor, a dropped wire or drifting pressure gauge can turn a bad guess into a costly shutdown.
>
> **MachinaSense-X** is a read-only, uncertainty-aware condition-monitoring platform built to fail safely. Every prediction comes from a SHA-256-verified, zero-pickle model bundle (`LR + XGBoost + 1D-CNN`) with temperature calibration, sensor-quality checks, and deliberate **`UNKNOWN` abstention** when evidence is unreliable.
>
> Under the hood, FastAPI and PostgreSQL/TimescaleDB coordinate multi-replica workers with **monotonic lease fencing tokens**, durable pending stream staging, and SHA-256-sealed diagnostic evidence records. A live React 18 / TypeScript control room connects 11 views directly to the backend — never silently falling back to fake data — and keeps **actuation strictly disabled** (`actuation_enabled=false`).
>
> We evaluated the full 3-model ensemble across **2,205 UCI 447 lab cycles** using five guarded, block-disjoint folds and honestly report both accuracy and coverage tradeoffs (`10.22%` four-component error at `36.83%` coverage), plus a **verified five-hour synthetic endurance checkpoint** processing **42,568 readings across 313 diagnostic cycles** with **313/313 matching digests** and **five restart recoveries**.

---

## Inspiration

Industrial reliability teams face a paradox: machine-learning models promise early fault insight, yet real sensor feeds are routinely noisy, missing, clipped, or shifted across operating conditions. When a monitoring tool forces a confident label onto corrupted telemetry, operators stop trusting it — or worse, act on a false alarm. We built MachinaSense-X around a simple engineering rule: **saying `UNKNOWN` honestly is safer and more useful than guessing confidently.**

## Problem Statement

1. **Overconfident predictions under sensor degradation:** Dropped channels, drift, or out-of-block operating shifts cause standard classifiers to emit high-confidence wrong labels.
2. **Silent failures & fragile prototypes:** Many demos swallow API errors, substitute hardcoded mock waveforms, or serialize unsafe `.pkl` models without integrity checks.
3. **Unsafe automation & multi-worker race conditions:** Unfenced background workers can overwrite newer diagnostics after lease expiry, and unreviewed automated work orders create operational risk.

## What MachinaSense-X Does

MachinaSense-X is an **advisory-only, read-only** industrial condition-monitoring platform (`actuation_enabled=false`, `auto_work_order_created=false`) featuring:

- **Shared `v1`/`v2` verified inference core** with calibrated confidence, entropy uncertainty, quality monitoring, and selective **`UNKNOWN` abstention**.
- **11-view React 18 / TypeScript control room:**
  1. `01 Fleet Overview` — tenant-scoped asset health, freshness, and live `/v2/observability/summary` KPIs.
  2. `02 Asset Diagnostics` — recorded cycle replay, `TEST ALL-MISSING` (`UNKNOWN`), and `DROP 6CH` checks.
  3. `03 Sensor Explorer` — multi-channel synchronized charts, playback scrubber, and CSV/JSON exports.
  4. `04 Investigation` — non-causal 17-channel L1 occlusion sensitivity, SHA-256-sealed evidence record, and label-separated operator feedback.
  5. `05 Alert Center` — persistent `OPEN → ACKNOWLEDGED / ASSIGNED / RESOLVED / DISMISSED` workflow with `alert_audit_log`.
  6. `06 RUL & Prognostics` — simulated NASA C-MAPSS FD001 longitudinal trajectories with optional retrospective ground-truth toggle.
  7. `07 Model Registry` — verified bundle status, provenance, and global-`admin` atomic promote/rollback lifecycle.
  8. `08 Enterprise Admin` — tenant-scoped RBAC users and live platform governance controls.
  9. `09 Reliability Lab` — 6-mode fault-injection stress sweep, train-reference drift report, and model shadow parity check.
  10. `10 Topology & Twin` — interactive 2D SVG hydraulic rig twin and backend counterfactual scenario simulator (`simulated` separated from `measured`).
  11. `11 Incidents & CMMS` — durable maintenance log and human-approved CMMS advisory JSON export (`auto_work_order_created=false`).
- **Durable distributed backend:** PostgreSQL/TimescaleDB migrations `001`–`009`, atomic CAS model registry with per-inference generation sync, monotonic lease fencing tokens, durable `pending_stream_events`, shared `/v2` sliding-window rate limiting, and transactional outbox retry/`DEAD_LETTER`.

## How It Was Built

- **Backend & Storage:** Python 3.12, FastAPI, Pydantic v2, SQLite WAL (local demo), PostgreSQL 16 + TimescaleDB 2.17.2 (continuous deployment path, migrations `001`–`009`), `scrypt` password hashing + DB-revoked JWT RBAC, Prometheus `/metrics`, and structured request-correlated logs (`X-Request-ID`).
- **ML & Reliability:** PyTorch (`CompactCNN1D`, CPU-friendly, `weights_only=True`), scikit-learn (`LogisticRegression`, `StandardScaler`), XGBoost (native JSON serialization + `inplace_predict()`), temperature scaling, Clopper-Pearson upper confidence bounds, drift checks, and batched 17-channel L1 occlusion sensitivity.
- **Industrial Connectivity (Read-Only):** Isolated Eclipse Mosquitto `2.0.20` MQTT adapter (authenticated TCP + ACLs verified in CI), read-only `asyncua` OPC-UA loopback adapter, and versioned `TelemetryEnvelopeV2`.
- **Frontend:** React 18, TypeScript, Vite, Recharts, responsive desktop & mobile (`390×844`) layouts, zero silent mock fallback on API failure.
- **CI/CD & Packaging:** Hardened non-root slim `Dockerfile.api` (`read_only: true`, `cap_drop: [ALL]`, zero `pillow`), 5-service production Docker Compose, GitHub Actions (`verify`, `browser-e2e`, `live-services`, and disposable `kind` cluster recovery + Trivy audit).

## AI Implementation

- **Zero-Pickle Multi-Bundle Registry:** Three SHA-256-verified bundles under `artifacts/registry/bundles/` (`ensemble_uci447@1.0.0` active, `xgb_uci447@1.0.0` pure JSON, `cnn1d_uci447@1.1.0` rollback history). Zero `.pkl`/`.joblib` files.
- **Ensemble Architecture:** Weighted fusion of pure-JSON Logistic Regression (`45%`), native-JSON XGBoost (`35%`), and `CompactCNN1D` (`20%`) over 238 engineered features + anti-aliased multi-rate sensor tensors (`17` hydraulic channels, `60 s` window contract).
- **Selective Abstention Policy:** Combines sensor validity (`mean_valid_fraction`), calibrated component confidence, quality flags, and covariate drift to output `NORMAL`, `WATCH`, `DEGRADED`, or deliberate `UNKNOWN` with explicit reason codes.
- **Attribution Integrity:** 17-channel mask-occlusion L1 sensitivity is explicitly marked **`causal_claim=false`** — it explains model sensitivity, not proven physical causality.
- **Separation of Datasets:** Hydraulic cycle-end diagnosis (`UCI 447` laboratory rig) is never conflated with prospective early warning (`NASA C-MAPSS` simulated turbofan trajectories) or bearing cross-unit benchmarks (`Paderborn`, `PHM2012/PRONOSTIA`, `NASA IMS`).

## Technical Architecture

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

*(Note: Direct UI replay calls the same verified diagnostic core while bypassing stream staging; the continuous stream path executes `python -m machinasense.serving.stream_worker` with full lease-fenced atomic commits.)*

## Key Innovations

1. **Deliberate `UNKNOWN` abstention with SHA-256-sealed evidence** (`PredictionRecord` hashes inputs, preprocessing, model bundle, calibration, and `registry_generation` before sealing).
2. **Per-inference cross-replica model consistency** (`sync_active_from_store()` runs on normal inference paths, failing closed if shared DB state references a missing/corrupt bundle).
3. **Monotonic lease fencing tokens** (inspired by Kleppmann's fencing model; expiring a lease sets `owner_id=''` without deleting the row so tokens and watermarks never reset).
4. **Honest multi-tier provenance separation** (`measured` vs `recorded_replay` vs `simulated` vs `offline_example`; retrospective RUL ground truth hidden by default).
5. **Hardened zero-`pillow` production API image** (`Dockerfile.api`), eliminating the unpatched transitive `pillow` advisory from the deployed API container while keeping the full Streamlit/dev image clearly documented.

## Challenges Encountered

1. **Cross-platform bundle hash mismatch (CRLF vs LF):** Resolved using narrowly scoped `.gitattributes` (`-text`) for legacy immutable bundles and canonical LF JSON serialization for new artifacts.
2. **Stale cross-replica inference & lease-release token reset:** Found that `release_asset_lease()` deleted rows (resetting `fencing_token` to `1` on re-acquire) via live PostgreSQL CI (`51510230544`), and that ordinary inference skipped registry sync; fixed both with regression tests.
3. **Out-of-block operating shift (Fold 2):** Guarded 5-fold CV exposed heavy `hydraulic_accumulator` concentration (`115`-bar class in Fold 2), raising out-of-block risk far above the legacy single-split exploratory number.
4. **Memory bloat during local replay:** Bounded `LRU(16)` decimated cycle caching plus XGBoost `inplace_predict()` cut demo RSS from `788.83 MB → 316.43 MB` (`-59.9%`).
5. **Alert Center horizontal clipping:** Visual screenshot review of `05 Alert Center` caught horizontal clipping inside a half-width 2-column grid card even though `documentElement.scrollWidth` reported `0`; fixed by stacking Alert Center and Alert Audit History full-width.

## Achievements & Verified Benchmarks

### 1. Full 3-Model Ensemble — Guarded 5-Fold Blocked CV (`UCI 447`, `n=2,205`, 40-cycle blocks, `gap=5`)
Source: [`artifacts/qualification/ensemble_guarded.json`](../artifacts/qualification/ensemble_guarded.json) & [`docs/RELEASE_CHECKPOINT.md`](RELEASE_CHECKPOINT.md). *Each fold refits LR, XGBoost, and a 12-epoch `CompactCNN1D` from scratch.*

| Policy (All Report Error **Together With** Coverage) | Accepted / 2,205 | 4-Component Errors | Coverage | Accepted Error | Promoted? |
|---|---:|---:|---:|---:|---|
| **Calibration-selected (deployed recipe)** | `812` | `83` | **`36.83%`** | **`10.22%`** | Reference policy |
| LR & XGB agree on all 4 components *(exploratory)* | `699` | `65` | `31.70%` | `9.30%` | No |
| Confidence ≥ `0.70` *(exploratory post-hoc)* | `408` | `2` | `18.50%` | `0.49%` | **No** (min fold cov `6.82%`, worst fold err `1.61%`) |
| Both rules *(exploratory post-hoc)* | `401` | `2` | `18.19%` | `0.50%` | No |
| Confidence ≥ `0.80` *(exploratory post-hoc)* | `198` | `0` | `8.98%` | `0.00%` | **No** (rejects entire Fold 0) |

- **Component-wise breakdown (separate `C223` LR+XGB 5-fold blocked CV, [`c223_component_selective_eval.json`](../artifacts/qualification/qual_20261224_v1rc4/c223_component_selective_eval.json)):** `cooler_condition` `0.56%` err @ `97.87%` cov · `pump_leakage` `1.41%` err @ `100.0%` cov · `valve_condition` `5.34%` err @ `91.79%` cov · `hydraulic_accumulator` `6.16%` err @ `30.93%` cov (primary bottleneck; complete 4-comp `7.28%` err @ `16.19%` cov, worst fold `13.04%`).

### 2. Verified Five-Hour Synthetic Endurance Checkpoint (Partial — Not 24h Qualified)
Source: [`artifacts/qualification/rc4_endurance_checkpoint_20261224.json`](../artifacts/qualification/rc4_endurance_checkpoint_20261224.json) & [`docs/ENDURANCE_CHECKPOINT_20261224.md`](ENDURANCE_CHECKPOINT_20261224.md).

| Metric | Verified Value |
|---|---:|
| Scope | Local `TestClient` app, actual model inference, synthetic telemetry, SQLite |
| Elapsed time | **`5 h 12 min 3 s`** (`18,723 s`) |
| Completed diagnostic cycles | **`313`** |
| Synthetic readings persisted | **`42,568`** |
| Prediction record digests independently recomputed & matched | **`313 / 313`** |
| Completed restart boundaries with subsequent successful cycle | **`5`** |
| SQLite integrity check / heartbeat gaps `>180 s` | **`ok` / `0`** (max gap `74.406 s`) |
| Cycle latency (mean / median / empirical p95) | `356.62 ms` / `297 ms` / `672 ms` |
| Process RSS (median / peak) | `106.03 MB` / `337.61 MB` |
| `heartbeat_prefix_sha256` | `0b62d27fb8904e4b0f6903fe1d39a44490cbecea9d8df464712fde9ac6896387` |

### 3. Matched Runtime Benchmark (`ensemble_uci447@1.0.0`, `RC4` on `f1fad6a`)
Source: [`artifacts/qualification/rc4_matched_replay.json`](../artifacts/qualification/rc4_matched_replay.json) (`0` errors across all 6 configs, `live_server_rss_mb: 393.38 MB`):
- `persist=false`: `c=1` `9.78 RPS` (`p50=98.5 ms`) · `c=4` **`14.58 RPS` (`p50=262.2 ms`)** · `c=8` `13.28 RPS` (`p50=589.9 ms`).
- `persist=true`: `c=1` `8.91 RPS` (`p50=108.3 ms`) · `c=4` **`11.66 RPS` (`p50=303.3 ms`)** · `c=8` `11.24 RPS` (`p50=679.6 ms`).

### 4. Repository & CI Verification (`origin/main` @ `f1fad6a`)
- **PR #1–#5 merged** (`#1` durable stream hotfix, `#2` RC4 validation & mobile fixes, `#3` soak verifier & slim image, `#4` 5-hour endurance checkpoint, `#5` RC4 portfolio handoff).
- **CI runs passing on `f1fad6a`:** `MachinaSense-X CI` ([`51716703103`](https://github.com/bnssaanirudh/machinaX/actions/runs/51716703103): `verify` + `browser-e2e`) and `Live Service Integration CI` ([`51716703562`](https://github.com/bnssaanirudh/machinaX/actions/runs/51716703562): `live-services`, TimescaleDB `001`–`009`, Mosquitto `2.0.20`, slim zero-`PIL` Compose).
- **Final 11-view local Playwright smoke (desktop `1440×900` + mobile `390×844`):** All `11/11` views PASS, `0` console errors, `0` page errors, `0 px` horizontal overflow.

## Lessons Learned

- Reporting selective error **without coverage** is misleading — a `0%` error rule that rejects an entire operating fold is not deployable.
- Live database CI catches distributed-systems bugs (like row-deleting lease release) that in-memory mocks miss.
- Automated `documentElement.scrollWidth` checks do not catch inner-card horizontal clipping — visual screenshot review is irreplaceable.

## Limitations (Honest Scientific & Operational Boundaries)

- **Not field-fleet validated or safety-certified.** `UCI 447` is a single laboratory hydraulic rig; cross-machine generalization (`Paderborn 31/31`: `0.6243` macro-F1, failing on 3/8 unseen bearings) remains challenging.
- **No 24-hour qualification yet:** Verified endurance is **`5 h 12 min 3 s`** (`full_24h_qualified: false`), synthetic telemetry over local SQLite `TestClient`.
- **No physical hardware or plant PLC validation:** `C87` (`BLOCKED`), `C104`, `C107`, `C139` remain open; MQTT/OPC-UA are tested via isolated loopback/container services only.
- **Out-of-block 5% selective-risk target unmet:** Guarded full-ensemble risk is **`10.22%` at `36.83%` coverage** (`hydraulic_accumulator` bottleneck in Fold 2).
- **Delivery semantics:** At-least-once processing with idempotent deduplication and monotonic lease fencing — **not** distributed exactly-once.
- **Unresolved security findings (disclosed, never suppressed):**
  - `pip-audit`: `pillow 13.0.0` (`CVE-2026-137940`, `fix_versions=[]`) — absent from deployed `Dockerfile.api`, present transitively only in legacy full `Dockerfile`/dev venv.
  - Bandit: `0 HIGH`, `1 MEDIUM` (`B608` at `src/machinasense/serving/stream_worker.py:58` — internal fixed SQL expression between two constants; all query values parameter-bound), `14 LOW`.
  - Disposable-cluster Trivy audit ([`51527291133`](https://github.com/bnssaanirudh/machinaX/actions/runs/51527291133)): `53 HIGH` package findings (`16` distinct CVE IDs), **`0 CRITICAL`**, none with an upstream supplied fixed version.

## Future Scope

- External compatible multi-machine hydraulic dataset validation and ordinal/hierarchical accumulator modeling.
- Authorized 24-hour uninterrupted PostgreSQL/TimescaleDB soak and physical ARM64/Jetson/industrial IPC benchmarks.
- Dedicated async inference worker queue and Redis/gateway rate limiting for large multi-plant fleets.
- Re-audit container base image and `pillow` once upstream patched versions are released.

## Technology Stack

`Python 3.12` · `FastAPI` · `Pydantic v2` · `PyTorch` · `scikit-learn` · `XGBoost` · `PostgreSQL 16` · `TimescaleDB 2.17.2` · `SQLite WAL` · `Eclipse Mosquitto 2.0.20` · `asyncua` · `React 18` · `TypeScript` · `Vite` · `Recharts` · `Docker` · `Kubernetes (kind audited)` · `Prometheus` · `Grafana` · `Playwright` · `GitHub Actions`

## Links, Screenshots & Demo References

- **GitHub Repository:** https://github.com/bnssaanirudh/machinaX (`v1.0.0-rc4` release line, `main` @ `f1fad6a`)
- **12 High-Resolution Screenshots (`2880×1800`, 2× DPR, `artifacts/hackathon_submission/`):**
  1. `00_landing_page.png` — Polished Landing Page (`v1.0.0-rc4`, *"Industrial AI that knows when to abstain"*)
  2. `01_fleet_overview.png` — Live Fleet Overview, Observability & State/Severity Distribution
  3. `02_asset_diagnostics_replay.png` — Visual Asset Diagnostics (Validity Bar, Confidence Bars, `UNKNOWN` Abstention)
  4. `03_sensor_explorer.png` — Synchronized Sensor Explorer with Playback & CSV/JSON Export
  5. `04_fault_investigation.png` — Evidence Lifecycle, Horizontal Ranked 17-Ch Occlusion & Copyable SHA-256 Digest
  6. `05_alert_center_audit.png` — Full-Width Persistent Alert Center & Vertical Audit Timeline
  7. `06_rul_prognostics.png` — Simulated NASA C-MAPSS Trajectory with Retrospective Ground-Truth Toggle
  8. `07_model_registry.png` — Zero-Pickle Verified Model Registry & Governance Controls
  9. `08_reliability_lab.png` — 6-Mode Fault-Injection Sweep, Drift Report & Shadow Parity
  10. `09_digital_twin_topology.png` — Flagship 2D SVG Hydraulic Twin (`illustrative topology`) & Counterfactual Bars
  11. `10_incidents_cmms.png` — 3-Stage HITL Lifecycle, Maintenance Log & Approved CMMS Export
  12. `11_mobile_console.png` — Responsive Mobile Console (`390×844`)
- **Curated Devpost Top 6:** `artifacts/hackathon_submission/devpost_top6/` (`00_landing_page.png`, `01_fleet_overview.png`, `02_asset_diagnostics_replay.png`, `04_fault_investigation.png`, `09_digital_twin_topology.png`, `05_alert_center_audit.png`).
- **Live Demo Runbook:** [`docs/LIVE_DEMO_RUNBOOK.md`](LIVE_DEMO_RUNBOOK.md) (3-minute walkthrough + 75-second highlight cut).
- **Private Demo Video Status (Do Not Upload Without Authorization):**
  - `docs/PORTFOLIO_HANDOFF_RC4.md` references a private 3-minute captioned MP4 at `artifacts/demo-video/MachinaSense-X_Private_RC4_Walkthrough.mp4` (not stored in this Git checkout).
  - Local untracked file present: `20261221-1131-29.7099001.mp4` (`50,686,431` bytes, `54.6 s`). *Kept strictly private; not uploaded or committed.*

## Pre-Existing Project & Contribution Disclosures

- **Pre-existing codebase:** MachinaSense-X is a student-owned project evolved across Phases I–XXII (`C01–C228`, `211 DONE / 16 PARTIAL / 1 BLOCKED`). **It was NOT built from scratch during a single hackathon weekend.** Exact event-window commits and baseline commits must be confirmed with organizers before submission.
- **Public dataset & license provenance:** UCI Hydraulic Systems `447` (`CC BY 4.0`, real lab test rig), UCI AI4I `2020` (synthetic tabular), NASA C-MAPSS (simulated trajectories), Paderborn Bearing (`CC BY 4.0`), PHM2012/PRONOSTIA (mirror, license unspecified — raw data not redistributed), NASA IMS (public legacy archive).
- **Eligibility gate:** Verify the controlling Devpost deadline (schedule vs rules page conflict flagged in [`docs/SLAY_HACKS_SUBMISSION.md`](SLAY_HACKS_SUBMISSION.md)) and obtain written organizer confirmation regarding pre-existing code before submitting.
