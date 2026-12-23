# Selective Classification & Fold 2 Root-Cause Validation (`C211`)

**Artifact:** [c211_selective_risk.json](../artifacts/qualification/qual_20261223_v1rc3/c211_selective_risk.json)
**Protocol:** 5-fold `StratifiedGroupKFold` over 40-cycle contiguous blocks with `gap=5` (`n=2,205` `UCI 447` cycles). Disjoint block-grouped calibration slices fit temperatures and thresholds; **zero evaluation-fold labels touched**.

## 1. Fold 2 Degradation Root Cause (Solved)
`cooler_condition`, `pump_leakage`, and `valve_condition` stay strong on Fold 2 (`0.9843`, `0.9843`, `0.9124`). **Fold 2's entire collapse (`0.4944` exact acc vs `0.8425` on Fold 1) comes from `hydraulic_accumulator` (`0.5888` acc, `0.5515` macro-F1):**
- Fold 2 concentrates **`121` samples of `115` bar** (`eval_accumulator_dist[2]=121`, vs `53`, `80`, `55`, `90` in Folds 0/1/3/4!), simultaneously starving training blocks of `115` bar examples and magnifying the `115↔130` / `100↔115` bar overlap.
- LR–XGB agreement rate drops to its lowest point on Fold 2 (`0.4562` vs `0.6175` on Fold 1).

## 2. Policy Comparison (Pooled Across All 2,205 Out-of-Block Cycles)

| Selective Policy | Pooled Cov | Accepted / Rejected | Pooled Exact Err | Clopper-Pearson 95% Upper | Worst-Fold Err | Meets `<5%` & `>=40%`? |
|---|---:|---:|---:|---:|---:|---|
| `blend_conf_5pct_cal` (empirical cal `<=5%`) | `37.4%` | `825 / 1,380` | `11.03%` | `12.99%` | `29.17%` | **NO** |
| `blend_disagreement_gated` *(negative finding)* | `38.8%` | `855 / 1,350` | `13.68%` | `15.77%` | `36.78%` | **NO** |
| `blend_clopper_pearson_ucb` (95% UCB) | `16.2%` | `357 / 1,848` | `7.28%` | `9.96%` | **`13.04%`** | **NO** |
| `blend_disagree_plus_margin` (agree + 95% UCB) | `15.8%` | `348 / 1,857` | **`6.90%`** | **`9.56%`** | **`12.50%`** | **NO** |

- **Key Positive Finding:** Clopper-Pearson 95% upper-bound thresholding (`blend_disagree_plus_margin`) **cuts worst-fold error more than 2× (`29.17% → 12.50%`)** and reduces pooled error from `11.03% → 6.90%`, at the honest cost of lower coverage (`15.8%`).
- **Key Negative Finding:** Standalone agreement gating *without* UCB tightening (`13.68%`) performed worse than standard confidence thresholding because calibrating on the smaller agreed subset yielded looser thresholds.
- **Ordinal Accumulator Check:** Argmax discrete bar MAE (`1.01–5.85` bar) outperformed softmax-expected pressure MAE (`4.48–6.65` bar) because temperature scaling (`T ~ 1.8–1.9`) smears probability mass onto non-adjacent pressure classes.
- **Honest Scientific Verdict:** **NO policy achieved `<5%` exact 4-component risk at `>=40%` coverage out-of-block on `UCI 447`.** Single-split `1.34–1.52%` results remain explicitly labeled exploratory. Clopper-Pearson intervals assume approximate i.i.d. within the accepted pool and are diagnostic, **not** distribution-free field guarantees.
