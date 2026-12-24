# MachinaSense-X Technical Interview Guide (`C197`)

> **Current RC4 handoff (24 December 2026):** use [portfolio handoff](PORTFOLIO_HANDOFF_RC4.md) and [current resume bullets](RESUME_PROJECT_DESCRIPTION.md) for latest claims. Historical versions, metrics and migration counts below describe earlier checkpoints, not the current release.

> Contains **30s / 90s / 5-min project pitches**, **role-tailored verified resume bullets**, and **80 project-specific technical Q&As** grounded strictly in real code and measured results in this repository.

## Project Pitches

- **30-Second Pitch:** "MachinaSense-X is an uncertainty-aware industrial condition-monitoring platform built with Python, FastAPI, PyTorch, PostgreSQL/TimescaleDB, and React. It ingests read-only multi-rate sensor telemetry, runs SHA-256-verified fault diagnosis with abstention (`UNKNOWN` on bad/OOD inputs), syncs a persistent digital twin, and generates human-approved maintenance advisories — with zero autonomous actuation, live CI across TimescaleDB/Mosquitto/Playwright, and `186` verified engineering tasks."
- **90-Second Pitch:** "Most ML monitoring demos assume clean sensors, output uncalibrated probabilities, and silently fall back to mock data. I built MachinaSense-X to solve the reliability gap end to end: consistent-hash sharded ingestion (`ShardedTelemetryDispatcher`), a 60-second causal windowing pipeline with watermarks and duplicate rejection, a shared v1/v2 `DiagnosticService` with train-only scaling, calibration, drift gating, and L1 occlusion attribution, and a SHA-256-sealed evidence record. On the backend, it supports SQLite WAL at the edge and TimescaleDB (`001–006`) in production behind one repository interface, with scrypt+JWT revocation, RBAC, rate limiting, outbox retry/DLQ, and Prometheus `/metrics`. I also benchmarked honestly — discovering that calibrated XGBoost/ensemble reaches `1.39–1.52%` exact error at `46.8–51.1%` coverage on UCI 447 vs `9.52%` for the standalone CNN1D, and fixing a 1-cycle lookahead leak in NASA C-MAPSS early warning that cut engine false alarms from `15%` to `0%` on FD001."
- **5-Minute Walkthrough Outline:** (1) Problem & safety invariants (`actuation_enabled=false`, `UNKNOWN` over guessing) → (2) Architecture & data flow (sharded dispatcher → pipeline → `DiagnosticService` → repo/twin/advisory) → (3) Real scientific rigor & bugs caught (CRLF/LF SHA-256 mismatch, post-seal digest mutation, 1-cycle EW lookahead, classical vs neural parity) → (4) Production engineering & benchmarks (`301.7 RPS`, `8/8` resilience suite, `0H/0M` Bandit, 3-job CI) → (5) Honest limitations (`v1.0.0-rc1`, `pillow` CVE, single-node locks, no physical PLC/K8s yet).

## Verified Role-Tailored Resume Bullets (copy only what matches target role)
- **AI/ML Engineer:** "Built MachinaSense-X multi-rate fault diagnosis & prognostics platform (PyTorch, XGBoost, scikit-learn) with disjoint calibration-set temperature scaling, drift-aware abstention, and 2nd-cycle confirmed NASA C-MAPSS early warning (`FD001` `eng_fa` `0.15 → 0.00`); calibrated `LR+XGB+CNN1D` ensemble achieved `0.884` macro-F1 and `1.39%` exact error at `51.1%` coverage (`UCI 447`), while transparently documenting unseen-bearing failure modes (`Paderborn 31/31`: `0.624` macro-F1)."
- **Backend / Distributed Systems Engineer:** "Architected multi-tenant FastAPI + PostgreSQL/TimescaleDB platform (`migrations 001–006`) featuring `ShardedTelemetryDispatcher` (consistent-hash FIFO per asset, bounded backpressure), transactional outbox retry/DLQ (`FOR UPDATE SKIP LOCKED`), `scrypt` + DB-revoked JWT RBAC, sliding-window `429`/`413` hardening, and Prometheus observability; scaled `/v2/fleet/overview` to `301.7 RPS` (`0` errors, `c=16`) with `8/8` fault-injection recovery checks passing."
- **Full-Stack Engineer:** "Shipped 11-view React 18 + TypeScript + Vite industrial control room with real `/v2` backend integration (fleet overview, live observability card, synchronized Recharts telemetry explorer with CSV/JSON export, 2D SVG hydraulic topology twin, incident/CMMS advisory workflow), zero silent mock fallback, and automated headless Chromium Playwright E2E CI."
- **DevOps / MLOps Engineer:** "Engineered 3-job GitHub Actions CI verifying Ruff, mypy, SHA-256 immutable cross-platform model bundles (`.gitattributes -text`, `weights_only=True`), non-root Docker builds, Playwright E2E, live TimescaleDB `pg_dump/pg_restore`, Mosquitto `2.0.20` auth/ACL, and 5-service production Compose boot; audited dependencies with Bandit (`0H/0M/11L`), CycloneDX SBOM, and `pip-audit`."

## 80 Project-Specific Technical Q&As

### A. Software Engineering, OOP & SOLID (1–8)
1. **Where do you apply Dependency Inversion (DIP)?** `OutboxEventWorker` (`src/machinasense/serving/event_worker.py`) depends on `OutboxRepoProtocol`, decoupling retry/DLQ logic from both SQLite `PlatformRepository` and `PostgresPlatformRepository`.
2. **Why share `DiagnosticService` across `/v1` and `/v2`?** Duplicating preprocessing/calibration risks silent train-serve skew; a single service ensures identical resampling, scaling, temperature scaling, quality checks, and digest sealing.
3. **Why Pydantic `ConfigDict(extra="forbid")` on request models?** Rejects unexpected/typoed fields immediately with HTTP `422`, preventing silent misconfiguration or mass-assignment attacks.
4. **How did you avoid post-seal mutation bugs?** In `DiagnosticService.diagnose()`, `quality["per_channel"]` was previously attached *after* `.sealed()`, breaking digest verification; moving it *before* `.sealed()` guarantees exact canonical SHA-256 integrity.
5. **Why deterministic JSON serialization for future bundles?** Canonical LF newlines and sorted keys produce identical SHA-256 hashes across Windows and Linux checkouts.
6. **Why separate `advisory/engine.py` from `platform_api.py`?** Pure domain logic stays unit-testable without HTTP/FastAPI boilerplate and can enforce `human_review_required=true` in one place.
7. **How does `PlatformRepository` enforce invariants at the DB layer?** SQL `CHECK(read_only=1)` on `devices` and `CHECK(advisory_only=1)` on `alerts` prevent bad application writes from silently toggling actuation.
8. **Why keep Streamlit alongside React?** Preserves legacy research notebook/diagnostic workflows while React serves the multi-tenant operational control room.

### B. Backend & REST API Engineering (9–16)
9. **How does `create_platform_app_from_env()` fail closed?** In `MACHINASENSE_ENV=production`, it raises `RuntimeError` if `MACHINASENSE_JWT_SECRET < 32` chars or `MACHINASENSE_DATABASE_URL` is missing — refusing silent SQLite fallback.
10. **What distinguishes `/health` from `/ready`?** `/health` checks process liveness (`200 OK`, version, `models_loaded`, `actuation_enabled=false`); `/ready` calls `repo.ping()` and returns `503` on DB outage.
11. **How is request correlation implemented?** HTTP middleware echoes caller `X-Request-ID` or generates a 16-hex UUID, attaches it to response headers, structured JSON logs, and error envelopes.
12. **How are validation errors sanitized?** Custom `RequestValidationError` handler strips raw request values/internals and returns `{error: {code: "VALIDATION_ERROR", message, request_id}, detail: [{loc, msg, type}]}`.
13. **Why `413` before reading/parsing huge JSON?** Checking `Content-Length > max_body_bytes` in middleware rejects oversized payloads cheaply before Pydantic allocates memory.
14. **Why keep `/v2/auth/login` responses `Cache-Control: no-store`?** Prevents browsers/proxies from caching issued bearer JWTs.
15. **How is `/v2/observability/summary` populated?** Queries actual persisted diagnostics, alerts, and incidents in the tenant scope plus `repo.ping()`, computing real recent abstention rate and `p50`/`p95` latencies.
16. **How do you prevent duplicate replay sequence numbers under concurrency?** `_next_replay_seq_block()` allocates monotonically increasing sequence blocks under a `threading.Lock`.

### C. Machine Learning, Calibration & Evaluation (17–24)
17. **Why did classical LR/XGBoost beat CNN1D on clean UCI 447?** Small dataset (`1,128` train cycles), fixed 60s steady-state structure, and rich 238 summary/quantile/RMS/slope features give tree/linear models strong inductive bias (`XGB 0.876`, `LR 0.804` vs `CNN1D 0.717`).
18. **Why keep CNN1D if XGBoost/ensemble is better offline?** CNN1D is the verified historical `v1.1.0` bundle and showed better resilience under heavy sensor dropout (`drop_70pct: 0.312` vs `LR 0.162` in matched `<=240 pt` testing); promoting a new ensemble requires a versioned bundle & governance gate rather than mutating history.
19. **How did `C185` achieve `<2%` exact error without test leakage?** Temperatures and joint `min(max_p)` thresholds were fitted **strictly on `calibration_ids` (`n=264`)** and applied untouched to `test_ids` (`n=282`): ensemble `1.39%` at `51.1%` coverage; XGB `1.52%` at `46.8%` coverage.
20. **What is the remaining `UCI 447` weakness?** Intermediate `hydraulic_accumulator` states `100` vs `115` bar overlap heavily (`F1 = 0.448 / 0.433` even in the best ensemble), limiting full-coverage exact accuracy to `0.74–0.77`.
21. **How did you fix the NASA C-MAPSS early-warning leak (`C173`)?** A 2-consecutive-cycle alarm `(i, i+1)` was previously timestamped at `i` (1-cycle lookahead). Moving `confirm_idx = i + 1` and Platt-calibrating hazards on disjoint `cal_engines` dropped `FD001` `eng_fa` from `0.15` to `0.00`.
22. **Why can't hydraulic cycle-end diagnosis be called early warning?** It observes the entire completed 60-second cycle before classifying current component state; genuine early warning requires causal longitudinal trajectories (`C-MAPSS`, `PHM2012`, `IMS`).
23. **Why report `Paderborn 31/31` failure on `K005`/`KA30`/`KI17`?** Bearing-disjoint evaluation exposes true unit-level shift (`0.624` macro-F1, 95% CI `[0.247, 0.888]`); hiding those 3 bearings behind random window splits would inflate accuracy dishonestly.
24. **Why is `CWRU LOLO 0.99–1.00` NOT unseen-equipment validation?** Same physical bearings appear under different motor loads; `LOLO` only tests operating-load shift, not unseen machines.

### D. Full-Stack & Frontend Engineering (25–32)
25. **How do you prevent silent mock fallback in React?** `ConsoleApp.tsx` tracks explicit `OperatingMode` (`CONNECTED_LIVE` vs `OFFLINE_EXAMPLE`) and surfaces a visible red `role="alert"` banner on `/v2` failure rather than substituting fixture data.
26. **Why store JWT in `sessionStorage` instead of `localStorage`?** Limits token persistence to the browser tab session while still surviving F5 page reloads; logout calls `/v2/auth/logout` to revoke `jti` server-side.
27. **Why did you build the digital-twin topology in 2D SVG?** Keeps app JS chunk small (`117 kB` / `34 kB` gzip), renders crisp at any DPI, supports keyboard/DOM accessibility, and avoids heavy WebGL bundles.
28. **How does the Sensor Explorer ensure exported data matches the UI?** CSV/JSON export serializes the exact backend telemetry rows currently rendered along with channel names and acquisition provenance.
29. **How did you fix the benign `404` console error in Playwright?** Added an inline SVG data-URI `<link rel="icon">` in `frontend/index.html`.
30. **Why is Recharts `554.59 kB` separated into a manual chunk?** Browser caches the third-party vendor chunk independently of application code updates (`117.35 kB`).
31. **What makes the alert center safe and auditable?** Every `ACK`/resolve/assign action sends an authenticated `PATCH` to `/v2/alerts/{id}`, appends to `alert_audit_log`, and displays the transition history post-reload.
32. **How are keyboard users supported?** `Ctrl+K` Command Palette (`CommandPalette.tsx`), explicit `aria-label`s, semantic `<button>`/`role="alert"`/`role="status"`, and reduced-motion-safe CSS.

### E. Database & Storage Engineering (33–40)
33. **Why SQLite WAL + PostgreSQL/TimescaleDB?** WAL gives concurrent readers + crash-safe writes for offline edge/demo use; TimescaleDB handles production hypertables, compression, retention, and `FOR UPDATE SKIP LOCKED`.
34. **Which composite indexes did `006_v1_indexes.sql` add?** `(tenant_id, status, asset_id)`, `(tenant_id, model_id, created_at DESC)`, `(tenant_id, state, created_at DESC)`, and `(tenant_id, asset_id, state, created_at DESC)`.
35. **What is a covering index scan in `EXPLAIN QUERY PLAN`?** `idx_assets_tenant_status` satisfies `SELECT asset_id FROM assets WHERE tenant_id=? AND status=?` purely from the B-tree leaf without touching the main table heap.
36. **Why make `006_v1_indexes.sql` strictly additive?** Enables zero-downtime rolling deploy and safe binary rollback without destructive down-migrations.
37. **How is idempotent telemetry ingestion enforced?** Primary key `(tenant_id, asset_id, sensor_id, sequence)` with `INSERT OR IGNORE` / `ON CONFLICT DO NOTHING` returns `inserted=False` on duplicates.
38. **How did migration `003 → 004` fix a PG runtime bug?** `acquisition_type` was `VARCHAR(32)`, overflowing longer provenance labels; widened to `VARCHAR(64)` via additive `ALTER TABLE`.
39. **How is `explain_query()` guarded against SQL injection/mutation?** Rejects any query not starting with `SELECT` and passes bound parameters separately.
40. **How was PostgreSQL backup/restore verified?** Live CI runs `PostgresPlatformRepository.pg_dump_command()` + `pg_restore_command(..., clean=False)` into a fresh database and verifies row counts, values, views, and tenant isolation.

### F. Distributed Systems & Concurrency (41–48)
41. **How does `ShardedTelemetryDispatcher` maintain per-asset order?** Consistent-hash routes `(tenant_id, asset_id)` to a single worker shard via `sha256` mod `n_workers`; each shard drains a FIFO `queue.Queue` sequentially.
42. **What happens when a shard queue fills up?** `put_nowait()` raises `queue.Full`; `submit()` increments `backpressure_rejected` and returns `False` instead of growing RAM unboundedly.
43. **Why don't you claim distributed exactly-once delivery?** Network/worker crashes after handler side effects but before ACK can cause redelivery; the true guarantee is **at-least-once delivery + idempotent processing**.
44. **How does `OutboxEventWorker` avoid double-claiming rows across PG replicas?** Uses `SELECT ... FOR UPDATE SKIP LOCKED` with status transitions and exponential backoff to `DEAD_LETTER`.
45. **How does the `60 s` pipeline handle late/out-of-order data?** Tracks watermarks with `allowed_lateness_s`, drops events beyond the late threshold or with future clock skew, and rejects duplicate sequences.
46. **How is double-inference of the same cycle prevented?** Deterministic `window_id = win_<sha256[:16]>` plus per-`(tenant, asset)` `threading.Lock`.
47. **What breaks if you scale this API horizontally to 3 replicas today?** In-memory rate limits, pipeline buffers, and shard queues are per-process; ingress must pin assets by hash or move locks/rate limits to Redis/Postgres.
48. **What happens on graceful shutdown of `ShardedTelemetryDispatcher`?** Enqueues `None` sentinels into every shard, drains buffered work cleanly, and joins worker threads with a timeout.

### G. Security & Governance (49–56)
49. **Why `scrypt` instead of SHA-256 or MD5 for passwords?** Memory-hard KDF resists GPU brute-forcing; salted per user with constant-time verification.
50. **How does server-side JWT revocation work across restarts?** Each token includes a `jti`; logout writes `(jti, expires_at_s)` into `revoked_tokens` in SQLite/PostgreSQL, checked on every protected call.
51. **How is tenant isolation enforced?** Every repository query filters by `claims.tenant_id`, and `_assert_tenant()` returns `403` on mismatches (except explicit global `admin`).
52. **Why `torch.load(..., weights_only=True)`?** Prevents arbitrary pickle code execution during checkpoint deserialization (closed 6 `MEDIUM` Bandit `B614` findings).
53. **What is the one open `pip-audit` vulnerability?** `pillow 13.0.0` `CVE-2026-137940` (`fix_versions=[]`), pulled transitively by `matplotlib`/`streamlit`; never imported in `src/`, `app/`, or `scripts/`; disclosed with `review-by 2027-01-31`.
54. **What does Bandit `B105` on `"token_type": "bearer"` mean?** A static-analysis false positive triggered by a dict key containing `"token"`; zero real secrets are committed.
55. **Why can't an operator self-promote a model?** `ModelGovernanceWorkflow` requires RBAC `reliability_engineer`+, validation → approval → promotion transitions, and rejects `automated=True` unapproved promotion.
56. **How do you prevent confidential data leaks to the public GitHub repo?** `public-main` is an orphan-lineage sanitized branch synced via explicit allowlist; `LEAKED_COUNT=0` and secret scan run before push, keeping dossiers and raw data local.

### H. System Design & Trade-Offs (57–64)
57. **Why not start with Kafka + microservices?** Overhead outweighs value for a single-rig/small-fleet advisory platform; modular monolith + `ShardedTelemetryDispatcher` + PG outbox keeps ops simple while keeping clean extraction seams.
58. **Why keep advisory generation deterministic instead of an LLM?** Safety-critical maintenance steps must never hallucinate torque specs or skip limitations; an LLM can optionally summarize *already verified* records later, never set policy.
59. **How would you handle 100× telemetry volume?** Partition MQTT/Kafka topics by `tenant_id:asset_id`, run stateless API replicas behind Nginx/Envoy with Redis rate limiting, enable TimescaleDB compression & continuous aggregates, and offload PyTorch/ONNX inference to dedicated workers.
60. **Why `.gitattributes` `-text` instead of rewriting historical hashes?** Preserves historical audit chain (`7b318a7c0adb...`) byte-for-byte across Windows/Linux/Docker while adopting canonical LF JSON for future bundles.
61. **How does the Digital Twin isolate simulations from reality?** `simulate_counterfactual()` operates on a copy (`deepcopy`/pure calculation), tags `validated_physical_forecast=false`, and never writes back into `measured` diagnostic records.
62. **Why abstain (`UNKNOWN`) instead of returning the argmax class?** Wrong high-confidence advice on dropped/corrupted sensors erodes operator trust faster than honest abstention.
63. **How do you handle cold-start vs warm-start latency?** `cnn1d_uci447@1.1.0` loads and SHA-256-verifies once at startup (`587 ms` cold vs `67 ms` warm), cached in `LocalModelRegistry`.
64. **Why separate `v0.5` hydraulic diagnosis from `C-MAPSS` RUL?** Different datasets, acquisition types, sampling structures, and evaluation metrics — pooling them into one headline score would be statistically invalid.

### I. Performance & Benchmarking (65–72)
65. **What bottleneck showed up in `C181` benchmarks?** `/v2/fleet/overview` scaled cleanly (`35.7 → 301.7 RPS`, `c=1..16`, `0` errors), whereas `/replay-recorded` hit `4.4 req/s` (`p50=902 ms`) because it runs full cycle replay + DB persistence + L1 occlusion (17 forward passes) synchronously on CPU.
66. **How would you speed up `/replay-recorded` 10×?** Export CNN1D/XGBoost to ONNX Runtime, compute L1 occlusion asynchronously or on demand for alerts/investigations, and batch telemetry inserts with `executemany`/PG `COPY`.
67. **Why was direct CNN1D inference `13.4 ms` p50 while HTTP replay was `902 ms`?** HTTP replay includes 17-channel L1 occlusion sensitivity (17× masked passes), resampling, DB inserts, twin sync, and JSON serialization.
68. **How much RAM did the benchmark process consume?** `324.12 MB` RSS (Python 3.12 + PyTorch CPU + FastAPI + XGBoost).
69. **Why disclose that `httpx` replaced `k6`/`locust`?** Truthful methodology reporting matters more than pretending unavailable tools were run; measurements still hit a real TCP `uvicorn` socket.
70. **How fast is `digital_twin` counterfactual simulation?** `p50=0.02 ms`, `p99=0.048 ms` (pure in-memory engineering calculation).
71. **What was SQLite WAL write throughput?** `338.61 ev/s` (`p50=1.091 ms`, `p99=8.878 ms`) with `n=500` durable commits.
72. **What recovery time was measured in `C183`?** DB outage `/ready` recovery: `12.976 ms`; full service restart recovery (reload model + state): `622.43 ms`.

### J. DevOps, CI/CD, Testing & MLOps (73–80)
73. **Why split CI into `verify`, `browser-e2e`, and `live-services`?** Keeps fast feedback (`ruff`/`mypy`/unit tests/Docker build), runs real headless Chromium UI journeys on a clean checkout, and isolates TimescaleDB/Mosquitto/5-service Compose in a dedicated workflow.
74. **Why test `pg_dump` and `pg_restore` in CI?** Unverified backups are not backups; restoring into a fresh DB catches DDL ordering and constraint issues early.
75. **How did `C183` test model corruption?** Mutated a temp copy of `best.pt` and asserted `LocalModelRegistry` fails closed instead of silently returning mock predictions.
76. **Why does `browser-e2e` run against real FastAPI instead of MSW mocks?** Mocks hide CORS, JWT revocation, payload schema mismatches, and persistence bugs after F5 reloads.
77. **What caught the `per_channel` post-seal bug?** Running live `service-integration.yml` against PostgreSQL where JSONB round-tripped `PredictionRecord.model_validate()` verified the digest.
78. **Why track `best.pt` directly via `.gitignore` negation?** Guarantees clean-clone Docker builds and CI runs reproduce exact inference without external artifact hosting flakiness.
79. **How do you prevent test register drift?** `test_z01_scope_consistency.py` and `test_qualification_consistency.py` assert that `docs/task_register.json` counts match `G10`, `G15`, `G16`, `G17`, `G18`, and `G19`.
80. **What is the difference between `v1.0.0-rc1` and stable `v1.0.0`?** `v1.0.0-rc1` is feature- and hardening-complete locally/in CI, whereas stable `v1.0.0` waits for physical edge hardware (`C87`/`C107`), plant PLC (`C104`), 24h soak (`C108`), `XJTU-SY` (`C112`), live K8s/cloud staging (`C138`/`C139`), and an upstream `pillow` fix.

## Phase XXI (`v1.0.0-rc3`) 10-Point Interviewer Walkthrough (`C219`)

1. **Why `ensemble_uci447@1.0.0` was selected:** Beats `cnn1d_uci447@1.1.0` on macro-F1 (`0.8962` vs `0.7616`), AURC (`0.0641` vs `0.2491`), and exploratory accepted error (`1.34%` vs `26.06%`), with zero-pickle artifacts (`pure JSON LR + native XGB JSON + weights_only=True CNN1D`) and `cnn1d` preserved in `history` for instant rollback.
2. **Why selective prediction is necessary:** Wrong high-confidence advice on dropped/OOD sensors destroys operator trust; returning `UNKNOWN` beats forcing coverage when evidence is weak or missing.
3. **How calibration works:** Disjoint `calibration_ids` fit per-component `TemperatureCalibrator` (`reg_lambda=0.01`, bounded `t_min=0.35`) and selective thresholds — zero tuning on held-out evaluation folds.
4. **Why blocked CV produced worse results (`C204`, `C211`):** Fold 2 concentrated `121` samples of `115` bar `hydraulic_accumulator` (nearly 2× other folds), pulling down `train` support and amplifying `115↔130` / `100↔115` bar overlap (`0.5888` acc vs `0.9050` on Fold 1). Clopper-Pearson 95% UCB + agreement cut worst-fold error `29.2% → 12.5%` at `15.8%` coverage; no policy met `<5%` at `>=40%` out-of-block.
5. **How concurrent event processing works (`C205`, `C213`):** Consistent-hash `ShardedTelemetryDispatcher` inside a process + durable `asset_leases` (atomic expiry/reclaim), monotonic watermarks, `telemetry_points` PK, and `idx_diagnostics_unique_sample` across replicas. Fixed real `PRAGMA journal_mode=WAL` cold-start lock & TOCTOU seeding race.
6. **How transactional outbox delivery works (`C133`):** `OutboxEventWorker` depends on `OutboxRepoProtocol`; PostgreSQL uses `SELECT ... FOR UPDATE SKIP LOCKED` with retries → `DEAD_LETTER`. Semantics: **at-least-once + idempotent deduplication** (never claims distributed exactly-once).
7. **How distributed model promotion is implemented (`C212`):** Shared `model_registry_state` table with atomic CAS (`generation == expected_generation`, stale writes → `409 Conflict`), global-admin-only RBAC (`403` for tenant `reliability_engineer`), cross-replica `sync_active_from_store()`, in-flight snapshot binding, and `model_governance_audit`.
8. **How inference latency & RSS were reduced (`C206`, `C214`):** Bounded `LRU(16)` decimated cycle cache (`788.8 → 317.9 MB` RSS!), XGBoost `inplace_predict()`, batched single-pass 17-ch L1 occlusion, and single-tx `insert_telemetry_batch()`.
9. **How database integrity is maintained:** Parameterized SQL, additive rollback-safe migrations `001`–`007`, `CHECK(read_only=1)` / `CHECK(advisory_only=1)`, `pg_dump`/`pg_restore` verified live in CI, and SHA-256 `PredictionRecord.sealed()`.
10. **Remaining engineering compromises:** Single-node rate limiter, no live K8s/cloud staging, no 24h soak yet, single-rig `UCI 447`, legacy full Dockerfile still carries transitive `pillow` (slim `Dockerfile.api` deployed in prod Compose has zero `PIL`), and `SLAY HACKS` originality rules require organizer confirmation.

