# MachinaSense-X — Verified Resume Project Descriptions (`v1.0.0-rc3`)

> **Verification Rule:** Every single number, technology, and claim below is backed by real code, tests, JSON artifacts, and triple-green remote CI on `https://github.com/bnssaanirudh/machinaX` (`origin/main` @ `0bc50aa`). Swap in only the bullet set matching your target role.

## Software Development Engineer (SDE)
**MachinaSense-X — Uncertainty-Aware Industrial Intelligence Platform** | *Python, FastAPI, React/TypeScript, PostgreSQL, Docker*
- Built a multi-tenant condition-monitoring platform (`204/220` verified tasks, `94` offline pytest, `mypy 98/98`) enforcing read-only safety invariants (`actuation_enabled=false`), `UNKNOWN` abstention on corrupted sensors, and SHA-256-sealed evidence records.
- Engineered cross-process concurrency controls (`PRAGMA journal_mode=WAL` retry, TOCTOU seeding fix, atomic CAS model registry, durable `asset_leases` with TTL expiry) verified across **2 live OS `uvicorn` processes** with zero duplicate writes.
- Cut demo RSS **`59.9%` (`788.8 → 316.4 MB`)** via bounded `LRU(16)` decimated caching and sped up HTTP replay **`6.2×` (`902 → 146 ms` p50 CNN1D)** via batched 17-ch L1 occlusion and single-transaction batch WAL persistence.

## Backend / Distributed Systems Engineer
**MachinaSense-X — Multi-Tenant Telemetry & Advisory Backend** | *Python 3.12, FastAPI, PostgreSQL/TimescaleDB, Mosquitto, Prometheus*
- Designed dual SQLite WAL / PostgreSQL (`migrations 001–007`) storage layer behind a unified `OutboxRepoProtocol` with covering composite indexes, `FOR UPDATE SKIP LOCKED` outbox retry/`DEAD_LETTER`, `pg_dump`/`pg_restore`, and `scrypt` + DB-revoked JWT RBAC.
- Hardened shared model governance with atomic Compare-And-Swap (`generation` → `409 Conflict`), global-admin-only RBAC (closing tenant `reliability_engineer` escalation), sliding-window `429`, `413` caps, `X-Request-ID`, and Bandit `0 HIGH / 0 MEDIUM`.
- Scaled `/v2/fleet/overview` to **`301.7 RPS` (`c=16`, `0` errors, p99 `84.2 ms`)** and verified **`8/8` fault-injection recovery checks** (`503 → 200` in `13.0 ms`, restart recovery `622.4 ms`).

## AI / ML Engineer
**MachinaSense-X — Calibrated Multi-Rate Fault Diagnosis & Prognostics** | *PyTorch, XGBoost, scikit-learn, NumPy, SciPy*
- Built a zero-pickle SHA-256-verified serving pipeline combining pure-JSON Logistic Regression, native XGBoost JSON (`inplace_predict()`, **`-28%` latency**), and `weights_only=True` CNN1D — achieving **`0.8962` macro-F1** and **`1.34%` accepted error at `52.8%` coverage** on the `UCI 447` split.
- Audited generalization rigorously via 5-fold guard-gapped blocked CV (`n=2,205`): diagnosed Fold 2 collapse (`115`-bar accumulator concentration) and applied Clopper-Pearson 95% UCB + agreement gating to cut worst-fold error **`29.2% → 12.5%`**, honestly disclosing `6.9%` pooled error vs the `5%` target.
- Fixed a 1-cycle lookahead leak in NASA C-MAPSS prospective early warning (`confirm_idx = i + 1` + disjoint `cal_engines` Platt calibration), reducing `FD001` engine false alarms **`0.15 → 0.00`** (`20/20` detected, Brier `0.026`).

## Full-Stack Engineer
**MachinaSense-X — Industrial Control Room & Digital Twin SPA** | *React 18, TypeScript, Vite, Recharts, FastAPI, Playwright*
- Shipped an 11-view React 18/TS console connected live to `/v2` REST endpoints with zero silent mock fallback: fleet overview with real `/v2/observability/summary` card, synchronized sensor explorer (CSV/JSON export), batched occlusion investigation, 2D SVG hydraulic digital twin, alert audit center, and human-approved CMMS export.
- Integrated automated headless Chromium Playwright E2E CI (`19/19` local checks, `0` console/page errors, `0 px` horizontal overflow) across real login, cycle replay, `UNKNOWN` abstention, reload persistence, and JWT revocation.

## MLOps / DevOps Engineer
**MachinaSense-X — Hardened Multi-Service CI/CD & Model Registry** | *GitHub Actions, Docker Compose, TimescaleDB, Mosquitto, Prometheus, Grafana*
- Built a 3-job GitHub Actions CI pipeline (`verify`, `browser-e2e`, `live-services`) verifying Ruff, mypy (`98/98`), clean-clone SHA-256 cross-platform model bundles (`.gitattributes -text`), Playwright E2E, live TimescaleDB `001–007` + `pg_dump`/`pg_restore`, Mosquitto `2.0.20` auth/ACL, and hardened 5-service prod Compose.
- Eliminated transitive `pillow 13.0.0` (`CVE-2026-137940`) from the deployed production API image via slim **`Dockerfile.api`** (`read_only: true`, `cap_drop: [ALL]`, `no-new-privileges:true`, `mem_limit: 1536m`), enforced by live CI assertion (`find_spec('PIL') is None`) inside the running Compose container.
