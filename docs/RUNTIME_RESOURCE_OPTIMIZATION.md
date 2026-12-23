# Runtime Memory & Inference Optimization (`C214`)

**Artifact:** [c214_memory_and_latency.json](../artifacts/qualification/qual_20261223_v1rc3/c214_memory_and_latency.json)

## 1. Memory RSS Reduction (`-59.9%`)
- **Root Cause:** `C206` cached all 2,205 full-resolution `parsed_cache.npz` arrays in memory (`788.83 MB` RSS).
- **Fix:** Bounded `OrderedDict` **`LRU(16)`** cache storing **only already-decimated `<=240 pt` channel dicts** (`pipeline.py`).
- **Measured Result:**
  - Start: `269.21 MB` → After all 3 bundles loaded: **`304.97 MB`** → After 20 cycles (evicting 4): **`307.25 MB`** → Bench end: **`316.43 MB`** (**`-472.40 MB` / `-59.9%`** vs `788.83 MB`!).
  - Live `uvicorn` server process (including child workers after load): **`387.21 MB`**.

## 2. XGBoost `inplace_predict()` Latency Wins
| Bundle | Direct p50 Before (`C206`) | Direct p50 After (`C214`) | +Batched 17-ch Occ Before | +Batched 17-ch Occ After |
|---|---:|---:|---:|---:|
| `cnn1d_uci447@1.1.0` | `14.517 ms` | **`12.496 ms`** | `17.904 ms` | **`15.699 ms`** |
| `xgb_uci447@1.0.0` | `44.704 ms` | **`32.283 ms`** (`-28%`) | `54.404 ms` | **`38.123 ms`** (`-30%`) |
| `ensemble_uci447@1.0.0` *(active)* | `46.122 ms` | **`42.006 ms`** (`-9%`) | `62.996 ms` | **`56.485 ms`** (`-10%`) |

## 3. HTTP `/replay-recorded` With Active `ensemble_uci447@1.0.0` (`0` errors!)
| Concurrency | Errors | RPS | p50 (ms) | p95 (ms) | p99 (ms) |
|---:|---:|---:|---:|---:|---:|
| 1 | 0 | `3.28` | `292.81` | `534.526` | `537.47` |
| 4 | 0 | `12.76` | `300.971` | `385.703` | `437.379` |
| 8 | 0 | `12.12` | `604.967` | `771.791` | `794.688` |

> **Honest Comparison:** With `cnn1d_uci447@1.1.0` (`15.7 ms` +occ) active and full-cache `.npz`, `C206` hit `146.0 ms` p50 at `c=4`. After switching to the higher-accuracy 3-model `ensemble_uci447@1.0.0` (`56.5 ms` +occ) and bounded `LRU(16)` (saving `472 MB` RAM!), `c=4` sits at `301.0 ms` p50 — still **`3.0×` faster** than the original `902.1 ms` `C181` baseline. Also fixed a real millisecond-nonce `sid` collision caught by `idx_diagnostics_unique_sample` during concurrent replays.
