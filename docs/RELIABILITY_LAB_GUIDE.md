# MachinaSense-X Advanced Reliability Lab Guide (Phase XVII, `C161–C170`)

## Purpose
The Reliability Lab evaluates **how the active verified diagnostic service behaves under controlled sensor faults, covariate shift, and shadow comparisons**, while persisting security state (`revoked_tokens`, `governance_models`) and human review records (`operator_feedback`) separately from frozen evidence.

> **Safety Invariant:** Strictly read-only (`actuation_enabled=false`). All injected corruptions carry `synthetic_perturbation=true` and never overwrite historical benchmark artifacts or trigger automatic retraining.

## Architecture
- **Persistence (`migrations/postgres/004_reliability_lab.sql` + SQLite `PlatformRepository`):** `revoked_tokens`, `governance_models`, `operator_feedback`, `reliability_experiments`.
- **Modules (`src/machinasense/reliability/`):**
  - `fault_lab.py`: 9 deterministic modes (`clean`, `drop_channels`, `all_missing`, `gaussian_noise`, `bias_drift`, `stuck_flatline`, `clip_saturation`, `packet_dropout`, `timestamp_jitter`) + risk-coverage / AURC / ECE evaluator (abstentions never count as correct).
  - `drift.py`: Train-reference standardized mean shift (`z_shift`), spread ratio, and `>3σ` tail fraction vs the active bundle's train-only `scaler.json`.
  - `shadow.py`: Non-mutating parity comparison (label agreement, abstention agreement, max probability delta, latency p50).
- **API (`/v2`):** `GET /v2/reliability/modes`, `GET /v2/reliability/drift/{asset_id}`, `POST|GET /v2/reliability/experiments`, `GET /v2/reliability/experiments/{run_id}`, `POST /v2/reliability/shadow-compare`, `POST|GET /v2/diagnostics/{id}/feedback`.
- **UI:** Tab `09 Reliability Lab` (6-mode stress sweep chart, drift table, shadow parity badge, JSON export) + label-separated Operator Feedback panel in `04 Investigation`.

## Key Measured Finding (`qual_20261222_p17`)
- Quality/missingness gating correctly reached **`100%` `UNKNOWN`** on `all_missing`, `drop_channels (0.70)`, and `clip_saturation (0.60)`.
- **Why drift monitoring is mandatory alongside confidence gating:** Under high `gaussian_noise (0.80)` and `bias_drift (0.50)`, `cnn1d_uci447@1.1.0` produced **overconfident** logits (`cov=0.917`, `abst=0.083`), whereas the train-reference drift monitor immediately flagged `+4σ` shift (`max_z=5.3853 → SHIFT_DETECTED` vs `1.3853 → NORMAL` clean).
