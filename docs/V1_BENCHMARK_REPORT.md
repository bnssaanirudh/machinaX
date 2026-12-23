# MachinaSense-X v1.0 Benchmark Report (`C181`, `C188`)

**Host:** Windows-11-10.0.26300-SP0 · Python 3.12.13 · 12 logical CPUs · 15.65 GB RAM · Bench RSS: `324.12 MB`
**Load Driver:** Multi-threaded `httpx` against live TCP `uvicorn` (`k6`/`locust` not installed). **Cycle origin:** `real_lab_rig`.

## Startup, Inference, Twin & Storage
| Operation | Metric |
|---|---|
| App cold / warm init | `587.36 ms` / `67.36 ms` |
| Direct `cnn1d_uci447@1.1.0` inference (n=40) | p50 `13.431 ms` · p95 `20.482 ms` · p99 `29.264 ms` |
| Digital-twin update + counterfactual sim | p50 `0.02 ms` · p99 `0.048 ms` |
| SQLite WAL write (`n=500`) | `338.61 ev/s` · p50 `1.091 ms` · p99 `8.878 ms` |
| SQLite WAL read (`limit=120`) | p50 `0.45 ms` · p99 `1.013 ms` |
| Live HTTP `/replay-recorded` inference (`c=4`) | `4.4 req/s` · p50 `902.071 ms` · p95 `944.294 ms` |

## HTTP `/v2/fleet/overview` Concurrency Scaling
| Concurrency | Requests | Errors | RPS | p50 (ms) | p95 (ms) | p99 (ms) |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 160 | 0 | 35.66 | 32.062 | 37.527 | 44.065 |
| 4 | 160 | 0 | 133.84 | 31.835 | 44.079 | 50.055 |
| 8 | 160 | 0 | 245.34 | 30.552 | 47.856 | 57.192 |
| 16 | 160 | 0 | 301.69 | 48.504 | 68.98 | 84.213 |

## SQLite `EXPLAIN QUERY PLAN` Index Verification (`C188`)
- **`assets_by_tenant_status`:** `SEARCH assets USING COVERING INDEX idx_assets_tenant_status (tenant_id=? AND status=?)`
- **`diagnostics_by_tenant_model`:** `SEARCH diagnostics USING INDEX idx_diagnostics_tenant_model_time (tenant_id=? AND model_id=?)`
- **`incidents_by_tenant_state`:** `SEARCH incident_reports USING INDEX idx_incidents_tenant_state_time (tenant_id=? AND state=?)`
- **`telemetry_lookup`:** `SEARCH telemetry_points USING INDEX idx_tp_lookup (tenant_id=? AND asset_id=? AND sensor_id=?)`
