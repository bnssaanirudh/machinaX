# MachinaSense-X Model Card v2 (`v0.2.0`)

Extends [MODEL_CARD.md](MODEL_CARD.md) with Phase XI–XV verified findings. **Never pool metrics across datasets.**

1. **UCI Hydraulic Systems 447 (3-seed frozen split `f87d7eb20655...`):**
   - Classical retained top baseline: `logistic_regression` **`0.8737`** > `gradient_boosting` `0.8532` > `random_forest` `0.8423` > `xgboost` **`0.8365 ± 0.0021`**.
   - Compact neural: `fusion_concat` `0.8258` > `fusion_quality_gated_v1.3` `0.8021` > `compact_transformer_1d` **`0.6615 ± 0.0309`** > `patch_mae_frozen_probe` **`0.6471`** > `cnn1d_12ep` `0.6420` > `gru_12ep` `0.6403` > `inception_time_1d` `0.5487` > `tcn_12ep` `0.5082`.
2. **Honest Negative Finding & v2 Fix — `AdaptiveSensorReliabilityFusion` (`C117` / `C117_v2`):**
   - **v1 (`2,559` params, raw mean/std context):** Under `6` dropped channels + `0.5` additive noise, removing raw operating-context features jumped F1 from **`0.2522 → 0.3552` (`+0.1030`)**.
   - **v2 (`10,247` params, clamped median/IQR robust context + dilated conv, 3 seeds, `artifacts/runs/phase12_research/c117_v2_ablation.json`):** Completely eliminated the shift penalty — **`v2_full_robust_context`** clean **`0.4908 ± 0.0183`**, shifted **`0.2999 ± 0.0288`** vs **`v2_no_context`** clean `0.4896 ± 0.0175`, shifted `0.2982 ± 0.0125` (`+0.0477` shifted over v1 `full_6signal`, `+0.0313` clean). Still trails larger `fusion_quality_gated_v1.3` (`0.8021`) and classical `logistic_regression` (`0.8737`).
3. **ONNX Runtime vs PyTorch (`cnn1d_uci447@1.1.0`, 282 real test cycles, `C141`–`C142`):**
   - **`onnx_fp32` selected:** `178.7 KB`, F1 `0.7616`, max diff `7.6e-6` (`2.0e-6` missing mask), top-1 agree `true`, p50 **`0.369 ms`** (`2,185/s`, **3.4× faster** than PyTorch eager `1.248 ms`).
   - **`onnx_dynamic_int8` rejected on CPU:** `64.3 KB`, F1 `0.7586`, top-1 agree `false`, p50 `2.900 ms` (~8× slower than ORT FP32).
4. **CWRU Equipment/Severity Generalization (`C118`):**
   - Leave-one-load-out (`0.9891–1.0000`) is operating-condition shift on recurring fault diameters — **NOT** unseen equipment.
   - Leave-one-fault-diameter-out: held `0.007"` `0.9560`, held `0.014"` `0.7465`.
5. **NASA C-MAPSS Early Warning (`C119`, official SHA-256 `13/13` verified):**
   - Strictly evaluated on engine-disjoint longitudinal trajectories (never hydraulic cycles). Median lead times `31.0–39.0` cycles across `FD001–FD004` at `100%` detection and `0.0033–0.0073` false alerts per healthy cycle (`15%–34%` of engines had ≥1 early false alert — report both metrics!).
