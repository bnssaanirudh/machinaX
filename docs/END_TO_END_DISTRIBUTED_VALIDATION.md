# End-to-End Distributed Validation — MachinaSense-X `v1.0.0-rc4` (`C221`, `C222`)

This report documents the concrete distributed-consistency gaps found during the Phase XXII baseline audit and the verified fixes applied before release freeze.

## 1. Per-Inference Cross-Replica Model Consistency (`C221`)

### Gap Found
In `v1.0.0-rc3`, `GET /v2/registry/models` synchronized `active_model_id` from shared `model_registry_state`, but **ordinary inference routes** (`/v2/diagnose`, `/v2/assets/{id}/replay-recorded`, `/v2/telemetry/batch` with `run_inference=True`) could keep using a process-local stale model if a promotion or rollback occurred on another replica.

### Fix Implemented
- `DiagnosticService.sync_active_from_store(repo)` ([diagnostic_service.py](file:///c:/Users/aniru/Downloads/machina/src/machinasense/serving/diagnostic_service.py)) now returns `(active_model_id, generation)` and **fails closed** (raising `ModelUnavailableError`) if shared storage points to a missing or unverified bundle.
- `TelemetryInferencePipeline.diagnose_and_persist()` ([pipeline.py](file:///c:/Users/aniru/Downloads/machina/src/machinasense/serving/pipeline.py)) calls `self.diag.sync_active_from_store(self.repo)` whenever `model_id is None`.
- `DiagnosticService.diagnose()` embeds `evidence["registry_generation"]` **before `.sealed()`**, so every canonical SHA-256 `PredictionRecord` records the exact model ID and shared registry generation used for inference.
- Legacy `POST /v2/governance/models/transition` now enforces global **`admin`** when `action == "promote"` (closing the tenant `reliability_engineer` bypass).

### Verified Evidence (`tests/integration/test_c221_c224_v1rc4.py`, `4/4 PASS`)
- `test_c221_two_replica_inference_syncs_without_registry_endpoint`: Spawns two independent OS `uvicorn` processes sharing SQLite WAL.
  1. Initial inference on Replica A and Replica B records original model & `registry_generation=1`.
  2. Promotes target model via Replica A (`generation=2`).
  3. Infers **directly on Replica B without ever calling `GET /v2/registry/models`** → returns target model & `registry_generation=2`.
  4. Rolls back via Replica A (`generation=3`) → direct inference on Replica B returns original model & `registry_generation=3`.
- `test_c221_fail_closed_on_missing_shared_registry_bundle`: Pointing `model_registry_state` at `ghost_bundle@9.9.9` raises `ModelUnavailableError` with zero silent fallback.

## 2. Durable Asset Leases & Fencing Tokens (`C222`)

### Gap Found
`asset_leases` prevented concurrent lease acquisition, but had no **monotonic fencing token** to reject writes from an expired worker that resumed processing after a new worker reclaimed the lease.

### Fix Implemented
- **Migration `008_v1_rc4_fencing.sql`** ([008_v1_rc4_fencing.sql](file:///c:/Users/aniru/Downloads/machina/migrations/postgres/008_v1_rc4_fencing.sql)): Adds `asset_leases.fencing_token BIGINT NOT NULL DEFAULT 0` and `lease_fenced_events(tenant_id, asset_id, window_id, fencing_token, owner_id, recorded_at)` PK `(tenant_id, asset_id, window_id)`.
- `acquire_asset_lease()` increments `fencing_token` monotonically **only on takeover** (not owner renewal) across both SQLite and PostgreSQL.
- `commit_fenced_window()` atomically verifies `(owner_id, fencing_token, lease_expires_at > NOW())` (using `SELECT ... FOR UPDATE` on PostgreSQL), inserts `(tenant_id, asset_id, window_id)` idempotently, and advances `watermark_time_s` monotonically.
- `POST /v2/assets/{asset_id}/lease` validates `owner_id` (`alnum/_-:`, `<=64`), binds principal `f"{claims.user_id}:{raw_owner}"`, and enforces `ttl_s` in `[1, 300]`.
- `POST /v2/assets/{asset_id}/lease/commit` returns **`409 STALE_FENCE_OR_DUPLICATE_WINDOW`** on expired tokens or duplicate window IDs.

### Verified Evidence
- Local SQLite WAL test (`test_c222_fencing_token_blocks_expired_worker`): Worker `w1` gets `fencing_token=1`, expires, `w2` takes over with `fencing_token=2`; `w1`'s stale commit returns `False`, `w2`'s first commit returns `True`, duplicate commit returns `False`.
- Remote PostgreSQL CI (`.github/workflows/service-integration.yml`): Applies `001`–`008` idempotently and verifies `commit_fenced_window` on live `timescale/timescaledb:2.17.2-pg16`.

## 3. Delivery Semantics & Remaining Limits
- **Actual guarantee:** **At-least-once processing with idempotent deduplication and monotonic lease fencing** — *not* distributed exactly-once delivery.
- **Process-local components:** `_SlidingWindowRateLimiter` and in-memory streaming sample buffers remain process-local; multi-replica production deployments should place a shared API gateway/Redis limiter in front of replicas and partition streams by `(tenant_id, asset_id)`.
