# MachinaSense-X Distributed Processing & Multi-Replica Consistency (`C205`)

> **Honest Scope:** This report clearly distinguishes **in-process thread sharding**, **verified two-process shared-database consistency**, and **multi-node clustered production deployments**.

## 1. Consistency Guarantees Verified

| Mechanism | Scope | Guarantee | Verification |
|---|---|---|---|
| `ShardedTelemetryDispatcher` (`platform_worker.py`) | Single process | Per-`(tenant_id, asset_id)` FIFO order via `sha256` mod `n_workers`, bounded queue backpressure, graceful drain | `test_c182_sharded_dispatcher_fifo_ordering_and_backpressure` |
| Idempotent telemetry PK `(tenant_id, asset_id, sensor_id, sequence)` | **Multi-process & multi-replica** | At-least-once delivery + deduplication (`INSERT OR IGNORE` / `ON CONFLICT DO NOTHING`) | **`test_c205_two_separate_os_processes_shared_wal_consistency`** (2 live OS `uvicorn` procs sharing 1 SQLite WAL DB: `20` inserted, `20` dup rejected, exact read visibility across both procs!) |
| Shared persistent JWT revocation (`revoked_tokens`) | **Multi-process & multi-replica** | Logout on replica 1 immediately rejects token with `401` on replica 2 | Verified in `test_c205` + live PG CI `51324872991` |
| Transactional outbox (`OutboxEventWorker`) | **Multi-process PostgreSQL** | `SELECT ... FOR UPDATE SKIP LOCKED` prevents double-claiming pending rows across PG workers; exponential backoff → `DEAD_LETTER` | Live TimescaleDB CI `51324872991` |
| Single-transaction batch telemetry write (`insert_telemetry_batch`) | Single transaction | All-or-nothing atomic commit for 180-pt cycle replay (`BEGIN IMMEDIATE` / `COMMIT` / `ROLLBACK`) | `test_c206_batch_telemetry_idempotency` |
| Composite indexes (`migrations/postgres/006_v1_indexes.sql`) | **PostgreSQL & SQLite** | Fast tenant-scoped queries without full table scans; additive rollback-safe DDL | `test_c188` + live PG CI `51324872991` |

## 2. Explicit Single-Node Limitations (NOT Yet Distributed)
1. **Per-Process Rate Limiter (`_SlidingWindowRateLimiter`):** Each API replica tracks request windows in memory; under `N` replicas, effective limit is up to `N × max_requests` until placed behind Nginx/Envoy/Redis.
2. **Per-Process Pipeline Window Locks (`TelemetryInferencePipeline`):** `self._buffers` and `self._asset_locks` are local to one process. Horizontal multi-replica streaming requires partitioning MQTT/Kafka topics by `tenant_id:asset_id` hash or moving buffer/lock state to PostgreSQL advisory locks / Redis.
3. **In-Memory Registry State Cache (`DiagnosticService.registry`):** Promoting or rolling back a model updates `registry_state.json` atomically on disk and swaps the calling process's `active_model_id`; sibling replicas require restart or periodic `registry_state.json` reload polling (not yet pushed via pub/sub).
4. **No Distributed Exactly-Once Claim:** As in standard database-backed systems, a crash after side effect but before commit/ACK causes redelivery — guaranteed semantics are **at-least-once + idempotent deduplication**.

## 3. Scaling Path & Alternatives Considered
- **Chosen:** Shared PostgreSQL/TimescaleDB (`FOR UPDATE SKIP LOCKED` + unique keys + persistent revocation) + deterministic hash sharding inside a process. Zero extra infrastructure cost for current scale.
- **Alternative Rejected (Now):** Kafka + Redis + ZooKeeper/KRaft cluster — unwarranted operational complexity prior to physical fleet rollout.
- **Next Step for Multi-Node Fleet:** Pin ingress/MQTT consumers by `sha256(tenant_id:asset_id)`, enforce API rate limits at the reverse proxy/gateway, and poll `registry_state.json` (or DB `active_model` table) with ETag/mtime refresh.
