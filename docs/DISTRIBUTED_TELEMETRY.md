# Durable Distributed Telemetry Coordination (`C213`)

## 1. Implemented Coordination Primitives (`007_v1_rc3_distributed.sql`)
- **`asset_leases` Table:** `PRIMARY KEY (tenant_id, asset_id)`, `owner_id`, `lease_expires_at`, `watermark_time_s`.
  - Atomic `acquire_asset_lease(tenant_id, asset_id, owner_id, ttl_s)`: grants ownership if unowned, already owned by caller, or **expired** (`lease_expires_at <= NOW()`). PostgreSQL uses single-statement `INSERT ... ON CONFLICT ... DO UPDATE ... WHERE` returning the row; SQLite uses `BEGIN IMMEDIATE`.
  - Monotonic `advance_asset_watermark()`: `GREATEST` / `MAX` scoped to current `owner_id` only (non-owners cannot advance watermarks!).
  - Exposed via `POST /v2/assets/{asset_id}/lease` (`409 LEASE_HELD` when another active worker owns the asset).
- **Duplicate Diagnostic Prevention:** Unique index `idx_diagnostics_unique_sample` on `diagnostics(tenant_id, asset_id, sample_id)` guarantees two replicas cannot persist duplicate diagnostics for the same deterministic window ID.
- **Transactional Outbox (`OutboxEventWorker`):** Existing PostgreSQL `FOR UPDATE SKIP LOCKED` worker guarantees multi-worker claiming without double-claiming active rows, with retries + `DEAD_LETTER`.

## 2. Explicit Delivery Semantics (No False Claims)
- **True Guarantee:** **At-least-once delivery + idempotent deduplication** (`telemetry_points` PK `(tenant_id, asset_id, sensor_id, sequence)`, `diagnostics` unique index `(tenant_id, asset_id, sample_id)`).
- **NOT Claimed:** Distributed exactly-once execution across arbitrary network partitions or process kills occurring between external side effects and DB commit.
- **Remaining Single-Node Component:** `_SlidingWindowRateLimiter` remains in-process (use gateway/Redis for multi-replica global rate limits). Avoided adding Kafka/Redis because PostgreSQL/TimescaleDB covers current scale cleanly with zero extra operational burden.

## 3. Verification
- `test_c213_durable_asset_lease_expiry_watermark_and_unique_window` (expiry reclaim, monotonic watermark, non-owner block, `IntegrityError` on duplicate diagnostic window).
- `test_c213_lease_http_endpoint` (`200` → `409 LEASE_HELD`).
- Live TimescaleDB CI in `.github/workflows/service-integration.yml`.
