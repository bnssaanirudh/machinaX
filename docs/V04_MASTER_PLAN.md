# MachinaSense-X v0.4 Master Plan — Phase XVI: Core Product Integration (`C151–C160`)

**Baseline Commit:** `718c774` (`feat/machinasense-x-v1`, `C01–C150`: `136 DONE / 13 PARTIAL / 1 BLOCKED`)  
**Remote `origin/main`:** `66a3065` ([CI `50803014697`](https://github.com/bnssaanirudh/machinaX/actions/runs/50803014697) 13/13 PASS, [Live Services CI `50803014419`](https://github.com/bnssaanirudh/machinaX/actions/runs/50803014419) 9/9 PASS)

## 1. Repository Audit Findings (Verified Before Edits)
| Gap | Exact Location | Impact |
|---|---|---|
| **v1 vs v2 inference split** | `serving/entrypoint.py` + `serving/api.py` vs `serving/platform_api.py` | v2 enterprise platform cannot load `LocalModelRegistry`, execute real model inference, persist diagnostics, or expose `/v2/models` / `/v2/diagnose`. |
| **No telemetry-to-inference pipeline** | `serving/platform_api.py` (`POST /v2/telemetry`) | Writes raw points only; never buffers windows, runs preprocessing/inference/calibration/abstention, updates asset status, or generates advisory alerts. |
| **Static React mocks** | `frontend/src/components/ConsoleApp.tsx` | `INITIAL_ASSETS`, `INITIAL_ALERTS`, `buildSeries()` (`Math.sin`), `buildRulSeries()` (`Math.sin`), static occlusion weights (`PS1=0.24`), and local-only `updateAlertState` bypass the backend. |
| **Auth / logout / silent fallback** | `frontend/src/components/ConsoleApp.tsx` | `Sign Out` never calls `POST /v2/auth/logout`; JWT is lost on page refresh; failed backend login falls back silently to static arrays. |
| **Real prospective early-warning bug (`C156`)** | `src/machinasense/prognostics/early_warning.py:85` | `if first_idx is not None and rul_e[first_idx] <= (2 * self.warning_horizon_cycles) or first_idx is not None and float(rul_e[first_idx]) > 0:` counts **any** early false alarm with `RUL > 0` as a true detection with inflated lead time! |
| **Missing DB tables** | `storage/repository.py`, `migrations/postgres/` | No persistent `diagnostics` or `alert_audit_log` tables. |
| **No persistent governance** | `serving/platform_api.py` | `ModelGovernanceWorkflow` remains in-memory (tracked honestly in known limitations; minimal change scope preserves existing API). |

## 2. Ticket Execution Order (`C151–C160`)
1. **`C151`** Unified `DiagnosticService` shared by v1 (`/v1/diagnose`, `/v1/models`) and v2 (`/v2/diagnose`, `/v2/models`, `/v2/diagnostics`), reusing `LocalModelRegistry` (`cnn1d_uci447@1.1.0`), scaler, `QualityMonitor`, `TemperatureCalibrator`, and `SelectivePolicy`. Fails explicitly with HTTP `503` if no verified model is available.
2. **`C152`** `TelemetryInferencePipeline`: `TelemetryEnvelopeV2` → validation → per-`(tenant, asset)` buffering → completed window → `DiagnosticService` → persist `diagnostics` → update asset status → create advisory alert (`advisory_only=True`). Rejects unsupported asset types and incomplete windows without fabricating diagnoses. Real recorded UCI 447 replay endpoint (zero labels sent to model).
3. **`C156`** Fix `ProspectiveEarlyWarningMonitor` line-85 logic bug + monotone check + unit tests; recompute & compare pre-fix vs post-fix C-MAPSS `FD001–FD004` metrics; expose `GET /v2/prognostics/trajectories` serving real evaluated trajectories (C-MAPSS simulated & PHM2012 real lab rig).
4. **`C158`** Add `alert_audit_log` persistence (SQLite + Postgres migration `003_diagnostics.sql`), actor/role/state audit trail, `GET /v2/alerts/{alert_id}/history`, permission checks, and UI rollback on error.
5. **`C159`** Complete runtime JWT handling (`sessionStorage` for refresh persistence), server-side `POST /v2/auth/logout` revocation, explicit expiry handling, RBAC-aware UI, and 4 explicit operating modes (`CONNECTED_LIVE`, `RECORDED_REPLAY`, `SIMULATED_DEMO`, `OFFLINE_EXAMPLE`) with zero silent fallback on backend error.
6. **`C153–C155` & `C157`** Wire Fleet Overview (search/filter/sort/freshness/states), Sensor Explorer (real backend telemetry, gaps, quality flags, playback, CSV/JSON export), Asset Diagnostics (real predictions/entropy/quality/reason codes/digest), and Investigation Workspace (real computed per-sensor occlusion sensitivity via `DiagnosticService.compute_occlusion_attribution`).
7. **`C160`** 15-step Golden-Path qualification test (real model inference, persistence across server restart, alert ack persistence, missing/corrupt `UNKNOWN`, cross-tenant `403`, `actuation_enabled=false`) + browser E2E + Gate `G16` + placement/interview docs.

## 3. Non-Negotiable Constraints
- Preserve `C01–C150`, historical runs, `actuation_enabled=false`, and confidential IP exclusions (`docs/IP_EVIDENCE_DOSSIER*.md`).
- No unnecessary model retraining, fabricated metrics, cloud spend, or GitHub push without explicit authorization.
