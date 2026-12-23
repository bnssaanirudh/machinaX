# MachinaSense-X Performance Optimization Report (`C206`)

**Artifact:** [c202_c206_benchmarks.json](../artifacts/qualification/qual_20261223_v1rc2/c202_c206_benchmarks.json)
**Baseline Artifact:** [c181_benchmarks.json](../artifacts/qualification/qual_20261223_v1/c181_benchmarks.json)
**Host:** Windows-11-10.0.26300-SP0 · Python 3.12.13 · 12 logical CPUs · 15.65 GB RAM

## 1. Bottlenecks Found & Engineering Fixes (Zero Evidence Loss)
1. **Repeated `.npz` decompression per HTTP request:** `load_recorded_hydraulic_cycle()` called `np.load("data/raw/uci_hydraulic_447/parsed_cache.npz")` on every single call → replaced with a thread-safe read-only parsed numpy array cache (**never caches predictions**).
2. **17 sequential unbatched occlusion forward passes:** `_occlusion_from_tensors()` ran 17 individual model calls → replaced with **ONE batched pass** (`(17, 17, 120)` tensor for CNN1D; single 17-row batch for XGB/Ensemble).
3. **180 individual SQLite write transactions per cycle replay:** `replay_recorded_cycle()` committed every telemetry row separately → replaced with single-transaction `insert_telemetry_batch()`.

## 2. Measured Before vs After (`POST /v2/assets/hyd_rig_01/replay-recorded`, `c=4`, `n=16`)

| Workload | Before (`C181`, `v1.0.0-rc1`) | After (`C206`, `v1.0.0-rc2`) | Change |
|---|---:|---:|---:|
| **`replay-recorded` (`persist=false`, `c=4`)** | `4.4 req/s` · p50 `902.071 ms` · p95 `944.294 ms` · p99 `958.344 ms` | **`26.39 req/s`** · p50 **`145.959 ms`** · p95 `182.317 ms` · p99 `185.153 ms` | **`6.0×` RPS · `6.2×` lower p50** |
| **`replay-recorded` (`persist=true`, 180 rows, `c=4`)** | *(unbatched: >1 s)* | **`18.01 req/s`** · p50 **`217.492 ms`** · p95 `283.494 ms` · p99 `283.562 ms` | Single atomic WAL tx |
| **Direct `cnn1d_uci447@1.1.0` + batched occlusion** | `~220+ ms` (17 sequential) | **`17.904 ms` p50** (`47.117 ms` p99) | **`~12×` faster attribution** |
| **Direct `xgb_uci447@1.0.0` (infer / +occ)** | N/A | `44.704 ms` / `54.404 ms` p50 | `DMatrix` creation overhead noted |
| **Direct `ensemble_uci447@1.0.0` (infer / +occ)** | N/A | `46.122 ms` / `62.996 ms` p50 | Full 3-model + 17-ch occ |

## 3. Honest Memory Trade-off
- Benchmark process RSS with **all 3 bundles + full cached `parsed_cache.npz` (2,205 cycles)** reached `788.83 MB` (vs `324.12 MB` prior). The 3 model bundles themselves occupy only **`4.9 MB` on disk**; the added RAM comes from caching the demo replay `.npz` arrays. Production API deployments serving live MQTT/OPC-UA streams do **not** load `parsed_cache.npz` unless `/replay-recorded` is invoked.
- Further optimization opportunity: switching `NativeXGBMultiHead` from `xgb.DMatrix(x)` to `booster.inplace_predict(x)` can reduce single-sample XGB latency significantly.
