# MachinaSense-X v0.4 Integration Report (Phase XVI, `C151–C160`)

**Local Branch:** `feat/machinasense-x-v1` · **Register Totals (`C01–C170`):** **`156 DONE / 13 PARTIAL / 1 BLOCKED` (`C151–C160`: `10/10 DONE`, `C161–C170`: `10/10 DONE`)**  
**Historical Baseline (`C01–C150`):** Preserved intact (`136 DONE / 13 PARTIAL / 1 BLOCKED`).  
**Prompt 01B Hardening & Phase XVII:** Verified `cnn1d_uci447@1.1.0/best.pt` clean-clone distribution + Dockerfile bundling, content-sensitive `input_manifest_hash`, causal `TelemetryInferencePipeline` hardening, `C156` pre/post comparison fix (`FD003` lead `39.0 → 35.5`), **`17/17` live headless Chromium Playwright E2E** (`qual_20261222_p01b/browser_e2e_report.json`), persistent JWT revocation & governance (`004_reliability_lab.sql`), and Reliability Lab (`qual_20261222_p17/reliability_lab_report.json`). See [RELIABILITY_LAB_GUIDE.md](RELIABILITY_LAB_GUIDE.md) and [G17.md](../artifacts/gates/G17.md).

## 1. Real Bugs Caught & Fixed During Phase XVI
1. **`ProspectiveEarlyWarningMonitor` logic defect (`src/machinasense/prognostics/early_warning.py:85`, `C156`):**
   - Pre-fix condition `or first_idx is not None and float(rul_e[first_idx]) > 0` counted **any** early false alarm (even at `RUL = 250 >> 60`) as a true detection with inflated lead time!
   - Corrected to strictly require **`0 < RUL <= 2 * warning_horizon_cycles`** plus monotonic non-increasing RUL validation.
   - Recomputed NASA C-MAPSS `FD001–FD004` (`artifacts/qualification/qual_20261222_v04/c156_early_warning_recompute.json`):
     - `FD001`: `det=1.0`, median lead `34.0` cycles, `FA=0.0028`/healthy cycle
     - `FD002`: `det=1.0`, median lead `35.0` cycles, `FA=0.0054`/healthy cycle
     - `FD003`: `det=1.0`, median lead `35.5` cycles, `FA=0.0033`/healthy cycle
     - `FD004`: `det=1.0`, median lead `45.0` cycles, `FA=0.0118`/healthy cycle
2. **`QualityMonitor.score_cycle()` JSON serialization defect (`diagnostic_service.py`):**
   - Returned a 2D NumPy `ndarray` `(17, 6)` which broke `json.dumps()` when persisting `diagnostics` records; converted into structured per-channel JSON (`valid_fraction`, `clip_fraction`, `flatline`, `vector`).
3. **Hard-coded unit string defect (`platform_api.py`):**
   - `TelemetryEnvelopeV2` schema validation rejected `'unit'` placeholder on `replay-recorded`; wired real engineering units from `HYDRAULIC_CHANNELS[ch].unit`.

## 2. Integrated Capabilities (`C151–C160`)
- **`DiagnosticService` (`C151`/`C157`):** Shared across v1 (`api.py` shrank 107 lines) and v2 (`platform_api.py`), fails closed HTTP `503` when no verified model bundle is loaded, computes real 17-channel mask occlusion `L1` sensitivity (`causal_claim=false`).
- **`TelemetryInferencePipeline` (`C152`):** Per-`(tenant, asset)` causal buffering, `diagnostics` persistence (`003_diagnostics.sql` + SQLite), asset status derivation, advisory alert creation + initial `alert_audit_log` entry, and held-out UCI 447 replay with zero label leakage.
- **Live 8-View Command Center (`C153–C159`):** Static `INITIAL_ASSETS`, `INITIAL_ALERTS`, `Math.sin` sensor/RUL curves, hardcoded occlusion weights, and local-only alert updates replaced by live `/v2` endpoints, `sessionStorage` JWT persistence across refresh, `POST /v2/auth/logout` revocation, expiry watcher, RBAC-gated buttons, optimistic alert rollback, and 4 explicit operating modes.
- **15-Step Golden Path (`C160`):** `tests/integration/test_c160_golden_path.py` (**`3/3 PASS`**) verified live inference, restart persistence across new FastAPI app + SQLite reopen, alert audit history (`OPEN → ACKNOWLEDGED`), `all_missing` `UNKNOWN` abstention, unsupported asset `400`, insufficient window, viewer `403`, cross-tenant `403`/`404`, revoked JWT `401`, and `actuation_enabled=false`.
