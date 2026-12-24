# MachinaSense-X — Placement Project Guide (RC4)

> **Current RC4 handoff (24 December 2026):** use [portfolio handoff](PORTFOLIO_HANDOFF_RC4.md) and [current resume bullets](RESUME_PROJECT_DESCRIPTION.md) for latest claims. Historical versions, metrics and migration counts below describe earlier checkpoints, not the current release.

## Current interview evidence

See [release checkpoint](RELEASE_CHECKPOINT.md) for the three-minute walkthrough. In the guarded three-model experiment, 83 of 812 accepted cycles were wrong across 2,205 cycles. A post-hoc stricter cutoff accepted only 198 and missed a full fold. Do not cite that result as verified reliability.

Explain how pending rows and a fencing token keep stale workers from committing. The optional background worker drains complete windows. SQL admission is shared across API replicas. In the local matched replay benchmark 96 requests across six configurations completed without errors, with 303 ms median latency at concurrency four with persistence. See [replay results](../artifacts/qualification/rc4_matched_replay.json). These measurements cover a single development host.

## Archived RC3 baseline and interview questions

> **Repository:** https://github.com/bnssaanirudh/machinaX (`origin/main` @ `0bc50aa`)
> **Verified Baseline:** `204 DONE / 15 PARTIAL / 1 BLOCKED` (`220` tickets) · Triple-green CI (`verify` + `browser-e2e` [`51337714070`](https://github.com/bnssaanirudh/machinaX/actions/runs/51337714070), `live-services` [`51337714056`](https://github.com/bnssaanirudh/machinaX/actions/runs/51337714056)) · `94` offline pytest · `mypy` `98/98` · `Bandit` `0 HIGH / 0 MEDIUM / 11 LOW`.

## 1. How to Present MachinaSense-X in 30s / 90s / 5 min
- **30 seconds:** "MachinaSense-X is an uncertainty-aware industrial condition-monitoring platform built with Python, FastAPI, PyTorch, XGBoost, PostgreSQL/TimescaleDB, and React. It ingests read-only multi-rate sensor streams, runs zero-pickle SHA-256-verified ensemble inference that abstains (`UNKNOWN`) when sensors fail or drift, coordinates multi-replica promotion via atomic CAS, and generates human-approved advisories — never actuating equipment."
- **90 seconds:** Emphasize **reliability over flashy AI claims**: shared `v1`/`v2` `DiagnosticService` serving `ensemble_uci447@1.0.0` (pure-JSON LR + native XGB JSON + `weights_only=True` CNN1D), real out-of-block 5-fold CV honesty (identifying why Fold 2 collapsed on `115`-bar accumulator support), durable PostgreSQL/SQLite coordination (`001`–`007`: CAS registry, global-admin RBAC, `asset_leases`, `FOR UPDATE SKIP LOCKED` outbox), `-59.9%` RSS optimization (`788.8 → 316.4 MB`), slim zero-`pillow` production container (`Dockerfile.api`), and real bugs caught by tests (`PRAGMA journal_mode=WAL` cold-start lock, TOCTOU seeding race, tenant RBAC escalation, millisecond replay collision).
- **5 minutes:** Follow the live walkthrough: (1) Fleet Overview + live `/v2/observability/summary`, (2) Asset Diagnostics: Replay Real Cycle (`ensemble_uci447@1.0.0`) → Test All-Missing (`UNKNOWN`), (3) Sensor Explorer CSV/JSON export + Investigation (batched L1 occlusion + non-causal disclaimer + SHA-256 digest), (4) 2D SVG Digital Twin counterfactuals (marked heuristic), (5) Incident approval (`auto_work_order_created=false`) + browser reload persistence, (6) Honest limitations (`v1.0.0-rc3`, blocked CV risk, external hardware/PLC/soak/K8s blockers).

## 2. Core Engineering Concepts Mapped to Actual Code
| Domain | Real Implementation | What You Can Explain & Defend |
|---|---|---|
| **Modular Architecture & Separation of Concerns** | `src/machinasense/{data,features,models,calibration,reliability,advisory,digital_twin,serving,storage,governance}` | Domain logic (`advisory/engine.py`, `tabular_ensemble.py`) runs unit tests with zero HTTP/FastAPI dependency |
| **SOLID Principles** | `OutboxRepoProtocol` (`serving/event_worker.py`) implemented by both `repository.py` and `pg_repository.py` | **DIP / LSP:** Same retry/`DEAD_LETTER` worker runs unmodified on SQLite WAL or PostgreSQL `FOR UPDATE SKIP LOCKED` |
| **Typed Contracts & Validation** | Pydantic `ConfigDict(extra="forbid")`, `schemas.py`, `schemas_v2.py`, `schemas/telemetry_envelope.v2.schema.json` | Rejects unknown fields (`422` sanitized envelope), binds `record_digest` via canonical SHA-256 |
| **Data Structures & Algorithms** | `OrderedDict` `LRU(16)` (`serving/pipeline.py`), `deque` sliding-window limiter (`serving/platform_api.py`), consistent-hash sharding (`serving/platform_worker.py`), Clopper-Pearson UCB (`run_c211_selective_risk_study.py`) | `O(1)` LRU eviction, `O(1)` amortized rate-limit eviction, `O(1)` `sha256(tenant:asset) % n_workers` routing, exact binomial upper confidence bound |
| **Concurrency & Transactions** | Per-`(tenant, asset)` locks (`pipeline.py`), `BEGIN IMMEDIATE` / `SELECT ... FOR UPDATE`, `PRAGMA busy_timeout=15000` + WAL retry (`repository.py`) | Verified across **2 separate live OS `uvicorn` processes** (`test_c205`, `test_c212`) |
| **Database Indexing & Migrations** | `migrations/postgres/001_core.sql` → `007_v1_rc3_distributed.sql`, `explain_query()` | Additive rollback-safe migrations; covering index scan on `(tenant_id, status, asset_id)`; unique window index `idx_diagnostics_unique_sample` |
| **Security & Tenant Isolation** | `serving/auth.py` (`scrypt`, HS256 JWT, persistent `revoked_tokens`), `ROLE_RANK`, global-admin-only promotion | Fixed real tenant-level `reliability_engineer` privilege escalation (`403`); zero pickle/joblib across all 3 model bundles |
| **ML Rigor & Failure Handling** | `calibration/temperature.py`, `reliability/policy.py`, `scripts/run_c204_grouped_cv.py`, `scripts/run_c211_selective_risk_study.py`, `prognostics/early_warning.py` | Leakage-free block splits, disjoint calibration sets, honest disclosure of `6.37–10.52%` out-of-block risk and Fold 2 root cause |
| **CI/CD & Container Hardening** | `.github/workflows/{ci,service-integration}.yml`, `Dockerfile.api`, `infra/docker-compose.prod.yml` | 3-job CI verifying Ruff, mypy, SHA-256 bundles, Playwright E2E, TimescaleDB `001–007`, Mosquitto `2.0.20`, and `PIL` absent in deployed Compose `api` |
| **Observability** | Prometheus `/metrics`, `/v2/observability/summary`, JSON logs with `X-Request-ID` | Live dashboard card consumes real backend stats; zero hard-coded metrics |

## 3. Real Bugs Caught & Fixed (High-Signal Interview Stories)
1. **CRLF/LF cross-platform SHA-256 mismatch (`A01`):** Historical JSON files hashed with CRLF on Windows failed Linux CI (`CorruptBundleError`). Fixed via `.gitattributes` (`artifacts/registry/** -text`) preserving historical provenance byte-for-byte + `write_canonical_json_lf()` for all future bundles.
2. **Post-seal digest mutation (`e1a4097`):** `per_channel` quality metrics were attached *after* `PredictionRecord.sealed()`, failing PostgreSQL JSONB round-trip validation. Moved inside `DiagnosticService.diagnose()` *before* `.sealed()`.
3. **1-cycle early-warning lookahead (`C173`):** Two-consecutive-cycle alarms `(i, i+1)` were timestamped at `i`. Moving `confirm_idx = i + 1` + disjoint `cal_engines` Platt calibration cut `FD001` engine false alarms `0.15 → 0.00`.
4. **Concurrent SQLite WAL cold-start (`C205`):** `PRAGMA journal_mode=WAL` bypasses `busy_timeout` on simultaneous header creation, causing `SQLITE_BUSY`, followed by a TOCTOU `demo_admin` seeding race. Fixed with bounded retry loop + unique-constraint guard.
5. **Tenant privilege escalation (`C212`):** Tenant `reliability_engineer` could previously promote the globally shared model affecting other tenants. Restricted `POST /v2/registry/{promote,rollback}` to global `admin` + atomic CAS `generation` (`409 Conflict`).
6. **Millisecond replay nonce collision (`C213`/`C214`):** Adding unique index `idx_diagnostics_unique_sample` exposed `int(time.time())` collisions during concurrent `/replay-recorded` load (`errors=1/5/6`). Fixed with ms timestamp + 6-hex nonce (`errors=0`).
7. **Missing `xgboost` in full `Dockerfile` (`be5c92d`):** Promoting `ensemble_uci447@1.0.0` broke Compose `api` boot in remote CI (`dfaaf0d`) — fixed immediately and re-verified triple-green (`be5c92d` → `0bc50aa`).
8. **Clean-CI Playwright occlusion failure (`aac4cc8`):** Synthetic offline fallback saturated logits yielding zero occlusion weights, so UI intentionally hid `<BarChart>`. Fixed test to require bar chart on real data and accept the explicit zero-weight explanation on clean offline CI.

## 4. What NOT to Overclaim in Interviews
- Do **not** claim distributed exactly-once delivery (it is **at-least-once + idempotent deduplication**).
- Do **not** claim field validation, safety certification, or early warning on hydraulic cycles (`UCI 447` is **one** lab rig; cycle-end diagnosis is not early warning).
- Do **not** claim `<5%` out-of-block error at `>=40%` coverage (`1.34%` holds on the single inspected `test_ids` split; 5-fold blocked CV shows `6.37–10.52%`).
- Do **not** claim live Kubernetes, cloud staging, physical edge/PLC, or 24-hour soak qualification (`v1.0.0-rc3` keeps those explicitly `PARTIAL`/`BLOCKED`).
