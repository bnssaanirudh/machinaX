# System Design Interview Guide — MachinaSense-X

## 1. High-Level Request & Data Flow
1. **Ingress (`MQTT` / `OPC-UA` / `Replay` / `HTTP /v2/telemetry/batch`):** Strict Pydantic `TelemetryEnvelopeV2` schema validation (rejects `NaN`/`Inf`, unknown units, leakage keys) → `IndustrialGateway` bounded per-`(tenant, asset)` ring buffers (`drop_oldest`/`reject_newest`, clock-skew & OOO tagging, dedup key set).
2. **Inference (`TelemetryInferencePipeline` → `DiagnosticService`):** Sorts strictly by `(device_time_s, sequence)` → checks asset-type compatibility & minimum window length → train-only per-channel scaling → anti-aliased resampling to `target_len=120` → `QualityMonitor` → `CompactCNN1D` (or `onnx_fp32`) → disjoint calibration `TemperatureCalibrator` → `SelectivePolicy` (`UNKNOWN` on low confidence/quality or all-missing) → optional 17-channel mask occlusion `L1` attribution → SHA-256 sealed `PredictionRecord`.
3. **Persistence & Alerts:** Single ACID transaction writes `telemetry_points` + `outbox_events` (`ON CONFLICT DO NOTHING` using `to_timestamp(%s)` in PG); `diagnostics` stores sealed record + attribution JSON; `alerts` + `alert_audit_log` enforce `CHECK(advisory_only=1)` and track actor/role/transition history.
4. **Serving & UI:** FastAPI `/v2` (HS256 JWT + RBAC + tenant-scoped queries + Prometheus `/metrics`) → React 18 Command Center (`sessionStorage` JWT, explicit operating modes, zero silent fallback).

## 2. How Concurrency, Consistency & Failure Recovery Work
- **SQLite standalone edge:** WAL mode + `check_same_thread=False` + `RLock` + `BEGIN IMMEDIATE` transactions (fixed multi-thread worker drops caught during Stage V tests).
- **PostgreSQL / TimescaleDB production:** Parameterized `psycopg` v3 queries, composite primary keys `(tenant_id, asset_id, sensor_id, sequence)` enforcing idempotency + tenant isolation at the storage layer, `FOR UPDATE SKIP LOCKED` in `OutboxRepoProtocol.claim_outbox_pending()` for safe multi-worker outbox draining (at-least-once delivery, NOT claiming distributed exactly-once!).
- **Crash recovery:** `OutboxEventWorker` retries with exponential backoff and moves poisoned payloads to `DEAD_LETTER`; SQLite online `backup()` & TimescaleDB `pg_dump`/`pg_restore` (`clean=False` + `timescaledb_pre_restore()`/`post_restore()`) verified round-trip.

## 3. Scaling Roadmap (10× → 100× Load)
- **Current bottleneck:** Single-process FastAPI + in-memory JWT revocation / `ModelGovernanceWorkflow` / `IndustrialGateway` ring buffers.
- **10× assets:** Externalize JWT revocation & gateway queues to Redis Streams/NATS; persist governance table in PostgreSQL; run dedicated inference workers (ONNX Runtime CPU/GPU) draining `outbox_events`.
- **100× assets:** Partition TimescaleDB hypertables by `(time, tenant_id)`, add read replicas for dashboard queries, enforce `ReadOnly` API vs ingest worker separation, add PgBouncer connection pooling, and deploy Kubernetes HPA (`2..6+` replicas) with Prometheus/OpenTelemetry SLO alerts.

## v0.5 System Design Additions (`C171–C180`)
- **Causal Window Assembly (`C174`):** Per-`(tenant, asset)` `threading.Lock` prevents concurrent double-inference; bounded `O(C*W)` channel buffers; watermarks (`max_t - allowed_lateness_s`); explicit 60-second hydraulic cycle duration contract; deterministic `win_<sha256[:16]>` idempotency; snapshot-before-clear persistence safety.
- **Persistent State Across Restarts (`C161`/`C175`/`C179`):** Migrations `001`–`005` persist telemetry, diagnostics (sealed *before* storage — caught real post-seal mutation bug!), alert audit logs, revoked JWT `jti`s, governance approvals (idempotent demo seeding across restarts!), digital twins, maintenance notes, and incident reports.
