# MachinaSense-X — System Design Interview Guide (`v1.0.0-rc3`)

> Companion diagram file: [V1_ARCHITECTURE.md](V1_ARCHITECTURE.md) (10 Mermaid diagrams matching actual code).

## 1. End-to-End Architecture Walkthrough
```text
Read-Only Industrial Sources (MQTT / OPC-UA / CSV / Replay)
   │  TelemetryEnvelopeV2 (seq, unit, device_time_s, ingest_time_s, quality_flags)
   ▼
ShardedTelemetryDispatcher (platform_worker.py)
   │  sha256(tenant_id:asset_id) % n_workers -> bounded Queue (backpressure)
   ▼
TelemetryInferencePipeline (pipeline.py)
   │  future-skew check · watermark · duplicate seq · 60s cycle contract
   │  durable asset_leases (PG 007) + idx_diagnostics_unique_sample
   ▼
DiagnosticService (diagnostic_service.py — shared v1/v2)
   │  zero-pickle SHA-256 bundle (ensemble_uci447@1.0.0 active; xgb & cnn1d loaded)
   │  ChannelScaler -> QualityMonitor -> ensemble soft-vote -> TemperatureCalibrator
   │  SelectivePolicy + Drift Gate -> batched 17-ch L1 occlusion (causal_claim=false)
   │  PredictionRecord.sealed() (canonical SHA-256 digest)
   ▼
PlatformRepository (SQLite WAL / PostgreSQL 001–007)
   ├── telemetry_points (PK dedup) + outbox_events (FOR UPDATE SKIP LOCKED -> DLQ)
   ├── diagnostics, alerts, alert_audit_log, revoked_tokens, operator_feedback
   ├── model_registry_state (CAS generation) + model_governance_audit
   ├── digital_twins (measured state isolated from heuristic sims)
   └── incident_reports -> human-approved CMMS JSON (auto_work_order_created=false)
   ▼
FastAPI v1.0.0-rc3 (rate limit 429, body cap 413, X-Request-ID, /ready, /metrics)
   ▼
React 18 / TypeScript SPA (11 views, live /v2/observability/summary, zero mock fallback)
```

## 2. How the 10 Core System Design Questions Are Answered
1. **Why each major technology was chosen:**
   - **FastAPI + Pydantic v2:** Typed contracts, `extra="forbid"`, auto OpenAPI `/openapi.json`, low-latency ASGI.
   - **SQLite WAL + PostgreSQL/TimescaleDB behind one repository interface:** Zero-setup local/edge operation AND real production hypertables, retention, `FOR UPDATE SKIP LOCKED`, and `pg_dump`/`pg_restore`.
   - **Pure-JSON LR + native XGBoost JSON + `torch weights_only=True`:** Zero pickle deserialization surface (`C202`), deterministic cross-platform SHA-256 integrity.
   - **React 18 + TypeScript + Vite + Recharts + 2D SVG:** Crisp telemetry charts, fast initial load (`117 kB` app chunk), accessible DOM SVG digital twin without WebGL bloat.
2. **Alternatives considered & rejected:** See [ARCHITECTURAL_DECISIONS.md](ARCHITECTURAL_DECISIONS.md) (Kafka, Redis, microservices, LLM safety policies, Three.js, pickle/joblib).
3. **How telemetry & inference work internally:** Envelopes enter via consistent-hash shard → checked for future skew & lateness watermark → stored idempotently → assembled into explicit `60 s` hydraulic windows → passed to `DiagnosticService` (binds active `LoadedModelState` once for in-flight safety!) → runs resampled CNN1D + 238-feature LR/XGB (`inplace_predict`) → calibrates → checks quality + drift gate → runs **single batched 17-channel L1 occlusion** → seals canonical digest before persisting.
4. **How concurrent operations & failures are managed:**
   - **Two-process writes:** Tested live (`test_c205`: `20` inserted / `20` dup across 2 OS `uvicorn` procs).
   - **Concurrent model promotions:** Atomic CAS `generation == expected_generation` (`409 Conflict` on stale write; `test_c212`).
   - **Asset ownership across workers:** `asset_leases` with TTL expiry & reclaim + monotonic watermark (`test_c213`).
   - **Failure degradation:** DB down → `/ready` `503` (recovers `12.98 ms` locally); corrupt bundle → `CorruptBundleError` fail-closed; all-missing sensors → `UNKNOWN`; outbox error → backoff retry → `DEAD_LETTER`.
5. **How database consistency is maintained:** Parameterized SQL only, `BEGIN IMMEDIATE` (SQLite) / `SELECT ... FOR UPDATE` (PG), primary/unique keys on `(tenant, asset, sensor, seq)` and `(tenant, asset, sample_id)`, `CHECK(read_only=1)` / `CHECK(advisory_only=1)`, additive migrations `001–007`, verified `pg_dump`/`pg_restore`.
6. **How data leakage & unreliable AI are prevented:** Contiguous/grouped splits with guard gaps before preprocessing, train-only `ChannelScaler`, disjoint calibration splits for temperature scaling & selective thresholds, explicit `UNKNOWN` abstention, drift gating, 2nd-cycle confirmed early-warning timestamps, honest negative-finding reporting.
7. **How performance bottlenecks were found & fixed:** See [PERFORMANCE_AND_SCALABILITY.md](PERFORMANCE_AND_SCALABILITY.md) (`902 → 146 ms` CNN replay, `788.8 → 316.4 MB` RSS, `44.7 → 32.3 ms` XGB direct).
8. **Current scaling limits:** Single-node in-memory rate limiter, single-process pipeline window buffers, synchronous CPU inference inside API workers, `UCI 447` single-rig corpus, no live K8s/cloud cluster yet.
9. **Evolution plan at 10× / 100× / 1,000× workload:**
   - **10× (~300 req/s reads, ~500 assets):** Stateless API replicas behind Nginx/Envoy + Redis/gateway rate limiting + `pgBouncer` + poll `model_registry_state.generation` on a short interval + offload L1 occlusion to background outbox worker for non-interactive streams.
   - **100× (~5,000 assets):** Partition MQTT/Kafka topics by `sha256(tenant_id:asset_id)`, run dedicated stateless ONNX/CPU inference worker pool reading from stream partitions, enable TimescaleDB compression + continuous aggregates (`1m`/`5m`/`1h`).
   - **1,000× (multi-region fleet):** Regional ingestion clusters, S3/OCI artifact registry with signed cosign container images, read replicas for dashboards/BI, multi-tenant quota enforcement, and automated drift-triggered retraining queues (still human-approved promotion!).
10. **What cannot be compromised even at scale:** `actuation_enabled=false`, `auto_work_order_created=false`, `causal_claim=false`, tenant scoping, fail-closed SHA-256 verification, and honest abstention over forced guessing.
