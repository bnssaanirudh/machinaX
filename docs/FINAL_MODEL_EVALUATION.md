# Final Model Evaluation — MachinaSense-X `v1.0.0-rc4` (`C223`)

Artifact: [`artifacts/qualification/qual_20261224_v1rc4/c223_component_selective_eval.json`](file:///c:/Users/aniru/Downloads/machina/artifacts/qualification/qual_20261224_v1rc4/c223_component_selective_eval.json)  
Script: [`scripts/run_c223_component_selective_eval.py`](file:///c:/Users/aniru/Downloads/machina/scripts/run_c223_component_selective_eval.py)

## 1. Protocol & Separation of Exploratory vs Confirmatory Evidence
- **Primary CV protocol (`C223`):** 5-fold `StratifiedGroupKFold` over 40-cycle contiguous blocks with `gap=5` (`n=2,205` cycles, single physical rig `UCI Hydraulic 447`). Both `LogisticRegression` (with train-only `StandardScaler`) and `XGBClassifier` (`n_estimators=100, max_depth=4, lr=0.08`) are **retrained and temperature-calibrated inside every fold** using disjoint calibration blocks and Clopper-Pearson 95% upper confidence bounds (UCB) targeting `<=5%` selective error.
- **CNN1D disclosure:** `CompactCNN1D` was not retrained 5× inside this CPU script; the deployed 3-model `ensemble_uci447@1.0.0` (`LR + XGB + CNN1D`) single-split figure (`0.8962` macro-F1, `1.34%` exact error at `52.8%` coverage) is strictly labeled **exploratory** because the legacy `test_ids` split was inspected in earlier phases.
- **Single-rig caveat:** `UCI 447` represents one laboratory hydraulic test rig, **not** an external multi-machine fleet.

## 2. Original COMPLETE 4-Component Exact Risk (Never Redefined)

| Metric | Measured Value (`LR + XGB`, 5-fold blocked CV) | Target | Status |
|---|---:|---:|---|
| Full 4-component coverage | `16.19%` (`357` accepted / `1,848` rejected) | `>=40%` | **UNMET** |
| Accepted exact error | `7.28%` | `<=5.0%` | **UNMET** |
| Clopper-Pearson 95% upper | `9.96%` | `<=5.0%` | **UNMET** |
| Worst-fold exact error | `13.04%` | `<=5.0%` | **UNMET** |

## 3. Component-Wise Selective Prediction (Reported Separately)

Allowing reliable components to return a diagnosis while uncertain components abstain (`UNKNOWN`) isolates where risk actually lives:

| Component | Macro-F1 (mean) | Coverage | Accepted / Rejected | Accepted Error | CP 95% UCB | Meets `<5%` & `>=40%` |
|---|---:|---:|---:|---:|---:|---|
| `cooler_condition` | **`0.9948`** | **`97.87%`** | `2,158 / 47` | **`0.56%`** | `0.90%` | **YES** |
| `pump_leakage` | **`0.9790`** | **`100.00%`** | `2,205 / 0` | **`1.41%`** | `1.89%` | **YES** |
| `valve_condition` | `0.8891` | `91.79%` | `2,024 / 181` | `5.34%` | `6.23%` | NO (`+0.34%`) |
| `hydraulic_accumulator` | `0.7339` | `30.93%` | `682 / 1,523` | `6.16%` | `7.89%` | NO (bottleneck) |

- **At-least-one-component-known coverage:** `100.0%`.
- **Key finding:** `hydraulic_accumulator` (especially the `115`-bar class concentration in Fold 2 identified in `C211`) is the primary bottleneck causing complete 4-component exact risk to miss the `<5%` / `>=40%` target.

## 4. Frozen Policy Decision
Retain the conservative **complete 4-component abstention contract** in the primary API (`actuation_enabled=false`) and expose per-component calibrated confidence/uncertainty alongside it. Do not claim unqualified `<5%` out-of-block full-system risk or external fleet generalization.
