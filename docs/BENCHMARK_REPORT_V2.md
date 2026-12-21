# MachinaSense-X Benchmark Report v2 (`v0.2.0`)

All runs are CPU-only (Windows 11 Build `26300`, 12 logical CPUs, 15.65 GiB RAM, no GPU). **NOT** external edge hardware or field-fleet measurements.

## 1. UCI Hydraulic 447 Classification (3 seeds `17, 42, 88`, 282 test cycles)
- Top classical: `logistic_regression` `0.8737`, `gradient_boosting` `0.8532`, `random_forest` `0.8423`, `xgboost` `0.8365 ± 0.0021`
- Top neural: `fusion_concat` `0.8258`, `fusion_quality_gated_v1.3` `0.8021` (`missing_6ch` AURC `0.352`), `compact_transformer_1d` `0.6615 ± 0.0309`, `patch_mae_ssl_probe` `0.6471`, `cnn1d` `0.6420`, `gru` `0.6403`, `inception_time_1d` `0.5487`, `tcn` `0.5082`.

## 2. Inference Runtime Comparison (`cnn1d_uci447@1.1.0`, batch-1 CPU, 1 thread)
| Runtime | Size (KB) | Macro-F1 | Top-1 Agree | p50 (ms) | p95 (ms) | p99 (ms) | Throughput |
|---|---:|---:|---|---:|---:|---:|---:|
| PyTorch FP32 (`best.pt`) | `543.0` | `0.7616` | ref | `1.248` | `4.179` | `5.745` | `600/s` |
| **ONNX Runtime FP32** | **`178.7`** | **`0.7616`** | **`true`** | **`0.369`** | **`0.957`** | **`1.132`** | **`2,185/s`** |
| ONNX Dynamic INT8 | `64.3` | `0.7586` | `false` | `2.900` | `5.420` | `5.969` | `312/s` |

## 3. Multi-Asset Gateway & Audit Soak (`C108`, short local run — NOT 24h)
- `4` concurrent assets, `2,000` events, actual duration **`3.609 s`**, throughput **`554.1 events/s`**, latency p50 `6.71 ms`, p95 `11.44 ms`, p99 `15.03 ms`, RSS `206.39 → 210.61 MB` (`+4.22 MB`), `0` dropped, `0` rejected, `2,000/2,000` SQLite hash-chain verified.

## 4. Hardware Qualification (`C107`)
- Host Windows x86_64 (`measurement_class="host_or_emulation"`): p50 `2.66 ms`, p95 `4.15 ms`, p99 `4.61 ms` (under concurrent build load). ARM64 Raspberry Pi / Jetson / Linux IPC remain pending physical hardware.

## 5. `AdaptiveSensorReliabilityFusionV2` (`C117_v2`, 3 seeds, 12 epochs, UCI 447)
- `v2_full_robust_context` (`10,247` params): clean **`0.4908 ± 0.0183`**, shifted (`6`-drop + `0.5` noise) **`0.2999 ± 0.0288`** (eliminates v1 raw-context `-0.1030` shift penalty; v1 `full_6signal` shifted was `0.2522`).
- `v2_no_context` (`10,247` params): clean `0.4896 ± 0.0175`, shifted `0.2982 ± 0.0125`.
