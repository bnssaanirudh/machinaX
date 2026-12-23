# MachinaSense-X `v1.0.0-rc1` Release Qualification Report (`C200`, Gate `G19`)

> **Why `v1.0.0-rc1` (not unqualified `v1.0.0`):** All 20 Phase XIX work packages (`C181–C200`) are implemented with real tests and artifacts (see **C185 caveat** below), bringing the register to **`186 DONE / 13 PARTIAL / 1 BLOCKED`** across **`200` tickets** (or exact live count in `docs/task_register.json`). Unqualified stable `v1.0.0` is intentionally withheld because real external blockers (`C87` physical edge device, `C104` plant PLC, `C108` 24h soak, `C112` `XJTU-SY`, `C138` live K8s, `C139` cloud staging, `pillow` `CVE-2026-137940`) remain open.

## 1. Phase XIX Highlights (`C181–C200`)
- **Performance Benchmarks (`C181`):** Cold/warm init `587.36 / 67.36 ms`, direct `cnn1d_uci447@1.1.0` inference `p50=13.431 ms / p99=29.264 ms`, SQLite WAL write `338.61 ev/s`, HTTP `/v2/fleet/overview` (`0` errors across `640` reqs): `c=1: 35.66 RPS (p99 44.07 ms)` → `c=16: 301.69 RPS (p99 84.21 ms)`. See [V1_BENCHMARK_REPORT.md](V1_BENCHMARK_REPORT.md).
- **Concurrency & Sharding (`C182`):** `ShardedTelemetryDispatcher` (`src/machinasense/serving/platform_worker.py`) guarantees deterministic per-`(tenant_id, asset_id)` FIFO ordering via `sha256` sharding, bounded queues (explicit backpressure rejection), and graceful flush/stop.
- **Resilience & Fault Injection (`C183`):** `8/8 PASS` (`artifacts/qualification/qual_20261223_v1/c183_resilience_report.json`): DB outage `503 → 200` (`12.976 ms`), corrupt `best.pt` fail-closed, all-missing `UNKNOWN`, dup/OOO handling, outbox retry/DLQ (`DELIVERED=1, DEAD_LETTER=1`), sharded FIFO + backpressure, restart recovery (`622.43 ms`), `429`/`413`.
- **Observability & Product Polish (`C184`, `C191`, `C192`):** Prometheus histograms/counters/gauges (`INFER_LATENCY`, `ABSTAIN_COUNTER`, `DRIFT_COUNTER`, `INCIDENT_COUNTER`, `TELEMETRY_COUNTER`, `RATE_LIMIT_COUNTER`, `QUEUE_DEPTH_GAUGE`, `MODELS_LOADED_GAUGE`), live `GET /v2/observability/summary` card inside Fleet Overview, JSON logs with `X-Request-ID`, inline SVG favicon (eliminates `404` console error).
- **Selective Classification & ML Reproducibility (`C185`, `C186`):** Strictly disjoint `train=1128 / cal=264 / test=282` (`split_hash=f87d7eb2...`) study (`artifacts/qualification/qual_20261223_v1/c185_selective_study.json`):

| Model (Calibrated on `cal_ids` only) | Mean Macro-F1 | Exact 4-Comp Acc | Mean ECE | AURC | Cal `<=5%` Cov | Test Cov | Test Exact Error |
|---|---:|---:|---:|---:|---:|---:|---:|
| `cnn1d_uci447@1.1.0` (active HTTP bundle) | `0.7173` | `0.4787` | `0.1008` | `0.2611` | `23.9%` | `29.8%` | `9.52%` (misses 5%) |
| `logistic_regression_238_temp` | `0.8042` | `0.6489` | `0.0483` | `0.1737` | `24.6%` | `35.5%` | `7.00%` (misses 5%) |
| `xgboost_238_temp` | `0.8760` | `0.7660` | `0.0459` | `0.0661` | `50.8%` | `46.8%` | **`1.52%`** (beats 5%) |
| `calibrated_ensemble_lr_xgb_cnn` | **`0.8840`** | `0.7411` | `0.0817` | `0.0729` | `53.4%` | **`51.1%`** | **`1.39%`** (beats 5%) |

> **Honest Research Note:** The offline calibrated ensemble/XGBoost hit `1.39–1.52%` error at `46.8–51.1%` coverage (with `0.0%` exact error through `39.7%` coverage on the ensemble!). However, the live HTTP `/v2` registry still serves `cnn1d_uci447@1.1.0` (`9.52%` test error at `29.8%` cov), and `UCI 447` `test_ids` were inspected previously — so this study is exploratory/follow-on rather than an untouched confirmatory trial.

- **Security Hardening (`C187`):** Bandit `0 HIGH / 0 MEDIUM / 11 LOW` (`15,189` LOC); sliding-window `429`, `413` payload cap, `nosniff`/`DENY`/`no-referrer`/`Permissions-Policy`/`no-store`, sanitized `422` errors, tight CORS. Open `pillow 13.0.0` CVE disclosed in [V1_SECURITY_REPORT.md](V1_SECURITY_REPORT.md).
- **Database Engineering (`C188`):** Additive migration `migrations/postgres/006_v1_indexes.sql` + `explain_query()` verifying covering/composite index usage across `assets`, `diagnostics`, `incident_reports`, and `telemetry_points`.
- **API & CI E2E (`C189`, `C190`):** OpenAPI `1.0.0-rc1`, structured `{error: {code, message, request_id}}`, and automated `browser-e2e` job added to `.github/workflows/ci.yml` running Playwright Chromium across all 11 views.
- **Portfolio, Architecture & Hackathon Docs (`C193–C199`):** [V1_ARCHITECTURE.md](V1_ARCHITECTURE.md), [V1_CLOUD_DEPLOYMENT.md](V1_CLOUD_DEPLOYMENT.md), [PLACEMENT_ENGINEERING_GUIDE.md](PLACEMENT_ENGINEERING_GUIDE.md), [TECHNICAL_INTERVIEW_GUIDE.md](TECHNICAL_INTERVIEW_GUIDE.md), [SLAY_HACKS_SUBMISSION.md](SLAY_HACKS_SUBMISSION.md), and rewritten [README.md](../README.md).

## 2. Qualification Evidence Summary
- **Local Verification & Remote CI:** Exact final commands, exit codes, and remote GitHub Actions run links are recorded in [G19.json](../artifacts/gates/G19.json) and updated after push verification.
- **Safety Invariants:** `actuation_enabled=false`, `auto_work_order_created=false`, `causal_claim=false`, `validated_physical_forecast=false`, zero silent mock fallbacks.
