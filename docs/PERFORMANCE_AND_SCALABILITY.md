# MachinaSense-X — Performance & Scalability Report (`v1.0.0-rc3`)

> **Measured host:** Windows-11-10.0.26300-SP0 · Python 3.12.13 · 12 logical CPUs · 15.65 GB RAM · Load driver: multi-threaded `httpx` against live TCP `uvicorn` (`k6`/`locust` not installed). All numbers copied verbatim from retained JSON artifacts.

## 1. Optimization Progression (Measured Before vs After)

| Metric | Baseline (`C181`, `rc1`) | Intermediate (`C206`, `rc2`) | Current (`C214`, `rc3`) | Source Artifact |
|---|---:|---:|---:|---|
| App cold / warm init | `587.36 / 67.36 ms` | — | — | [c181_benchmarks.json](../artifacts/qualification/qual_20261223_v1/c181_benchmarks.json) |
| SQLite WAL write (`n=500`) | `338.61 ev/s` (p50 `1.091 ms`) | Batch single-tx (`180` rows) | Batch single-tx | [c181_benchmarks.json](../artifacts/qualification/qual_20261223_v1/c181_benchmarks.json) |
| SQLite WAL read (`limit=120`) | p50 `0.45 ms` / p99 `1.013 ms` | — | — | [c181_benchmarks.json](../artifacts/qualification/qual_20261223_v1/c181_benchmarks.json) |
| HTTP `/v2/fleet/overview` (`c=1..16`, `0` err) | `35.66 → 301.69 RPS` (p99 `44.1 → 84.2 ms`) | — | — | [c181_benchmarks.json](../artifacts/qualification/qual_20261223_v1/c181_benchmarks.json) |
| Direct `cnn1d_uci447@1.1.0` (infer / +occ) | `13.431 ms` / ~`220+ ms` (17 seq passes) | `14.517 / 17.904 ms` | **`12.496 / 15.699 ms`** | [c214_memory_and_latency.json](../artifacts/qualification/qual_20261223_v1rc3/c214_memory_and_latency.json) |
| Direct `xgb_uci447@1.0.0` (infer / +occ) | — | `44.704 / 54.404 ms` | **`32.283 / 38.123 ms`** (`-28%`/`-30%`) | [c214_memory_and_latency.json](../artifacts/qualification/qual_20261223_v1rc3/c214_memory_and_latency.json) |
| Direct `ensemble_uci447@1.0.0` (infer / +occ) | — | `46.122 / 62.996 ms` | **`42.006 / 56.485 ms`** (`-9%`/`-10%`) | [c214_memory_and_latency.json](../artifacts/qualification/qual_20261223_v1rc3/c214_memory_and_latency.json) |
| HTTP `/replay-recorded` (`c=4`, `persist=false`) | `4.4 req/s` · p50 `902.071 ms` | `26.39 req/s` · p50 `145.959 ms` *(CNN1D + full RAM cache)* | `12.76 req/s` · p50 `300.971 ms` *(Ensemble + `LRU(16)`, `0` err)* | [c202_c206_benchmarks.json](../artifacts/qualification/qual_20261223_v1rc2/c202_c206_benchmarks.json), [c214_memory_and_latency.json](../artifacts/qualification/qual_20261223_v1rc3/c214_memory_and_latency.json) |
| Benchmark Process RSS (3 bundles loaded) | `324.12 MB` *(1 bundle)* | `788.83 MB` *(full `.npz` in RAM!)* | **`316.43 MB`** (**`-59.9%`**) | [c214_memory_and_latency.json](../artifacts/qualification/qual_20261223_v1rc3/c214_memory_and_latency.json) |
| Live `uvicorn` server RSS (all children) | — | — | **`387.21 MB`** | [c214_memory_and_latency.json](../artifacts/qualification/qual_20261223_v1rc3/c214_memory_and_latency.json) |

## 2. Database Indexing Verified (`EXPLAIN QUERY PLAN`, `006_v1_indexes.sql`)
- `assets_by_tenant_status`: **`SEARCH assets USING COVERING INDEX idx_assets_tenant_status (tenant_id=? AND status=?)`**
- `diagnostics_by_tenant_model`: `SEARCH diagnostics USING INDEX idx_diagnostics_tenant_model_time (tenant_id=? AND model_id=?)`
- `incidents_by_tenant_state`: `SEARCH incident_reports USING INDEX idx_incidents_tenant_state_time (tenant_id=? AND state=?)`
- `telemetry_lookup`: `SEARCH telemetry_points USING INDEX idx_tp_lookup (tenant_id=? AND asset_id=? AND sensor_id=?)`

## 3. Complexity Summary
| Component | Time Complexity | Space Complexity |
|---|---|---|
| `_SlidingWindowRateLimiter` | `O(1)` amortized per request | `O(R)` hits in active 60 s window |
| `ShardedTelemetryDispatcher` | `O(1)` shard hash route | `O(n_workers × max_queue)` bounded |
| `LRU(16)` decimated cycle cache | `O(1)` lookup / eviction | `O(16 × 17 × 240)` (`< 2 MB`) |
| Batched 17-ch L1 occlusion | `1` batched forward pass (`B <= 17`) | `O(17 × C × L)` |
| `extract_rich_238_features_arrays` | `O(C × L)` | `O(238)` floats |

## 4. Known Scalability Bottlenecks & Next Optimizations
- Synchronous CPU inference & occlusion inside HTTP workers cap write-heavy replay throughput (`~12.8 req/s` at `c=4` with 3-model ensemble + 17-ch occlusion). Async/on-demand occlusion + ONNX Runtime + dedicated worker pool remove this ceiling.
- In-process rate limiting & pipeline window buffers need gateway/Redis rate limiting and hash-partitioned stream ingestion before multi-node horizontal autoscaling.
- Unexecuted: `k6`/`locust` distributed load test, multi-million-row TimescaleDB compression benchmark, and 24-hour continuous soak (`C108`/`C216`).
