# MachinaSense-X Model Serving, Promotion & Independent Evaluation (`C202`, `C203`, `C204`)

## 1. Zero-Pickle Immutable Bundle Comparison (`C202`)
All three bundles under `artifacts/registry/bundles/` are SHA-256-verified with **ZERO `pickle`/`joblib` files** (`LR` = pure canonical LF JSON; `XGBoost` = native XGBoost JSON booster; `CNN1D` = `torch.load(..., weights_only=True)`).

| Bundle (`artifacts/registry/bundles/`) | Size (KB) | Direct p50 (ms) | +Batched 17-ch Occ p50 (ms) | `UCI 447` Macro-F1 *(exploratory)* | Exact 4-Comp Acc | ECE | AURC | Cal-Thr Cov | Accepted Exact Err *(exploratory)* | All-Missing |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `cnn1d_uci447@1.1.0` *(preserved in history)* | `550.28` | **`14.517`** | **`17.904`** | `0.7616` | `0.4823` | `0.0724` | `0.2491` | `50.4%` (`142/140`) | `26.06%` | `UNKNOWN` |
| `xgb_uci447@1.0.0` *(7 pure JSON files)* | `1,866.50` | `44.704` | `54.404` | `0.8760` | **`0.7660`** | **`0.0459`** | `0.0661` | `46.8%` (`132/150`) | `1.52%` | `UNKNOWN` |
| **`ensemble_uci447@1.0.0`** *(promoted candidate)* | `2,489.28` | `46.122` | `62.996` | **`0.8962`** | `0.7624` | `0.0847` | **`0.0641`** | **`52.8%`** (`149/133`) | **`1.34%`** | `UNKNOWN` |

> **Deployment Choice Rationale:** `ensemble_uci447@1.0.0` (`0.45*LR + 0.35*XGB + 0.20*CNN1D`) is promoted as active in `LocalModelRegistry` because it achieves the highest macro-F1 (`0.8962`), lowest AURC (`0.0641`), highest coverage (`52.8%`), and lowest exploratory accepted error (`1.34%`), while retaining CNN1D's waveform sensitivity. `xgb_uci447@1.0.0` stays registered for its stronger raw calibration (`ECE=0.0459`), and `cnn1d_uci447@1.1.0` stays intact in `registry_state.json` `history` for instant atomic rollback.

## 2. True Distinct-Model Shadow Comparisons (`C203`, `n=20`)
- **`cnn1d_uci447@1.1.0` vs `ensemble_uci447@1.0.0`:** `abstention_agreement=0.40`, `label_agreement=0.40`, `max_abs_prob_delta=0.7963`, `status=DIVERGENCE_DETECTED`, `primary_only_advisory_mutated=false`.
- **`cnn1d_uci447@1.1.0` vs `xgb_uci447@1.0.0`:** `abstention_agreement=0.50`, `label_agreement=0.50`, `max_abs_prob_delta=0.9997`, `status=DIVERGENCE_DETECTED`.
- **`xgb_uci447@1.0.0` vs `ensemble_uci447@1.0.0`:** `abstention_agreement=0.90`, `label_agreement=0.90`, `max_abs_prob_delta=0.6498`, `status=DIVERGENCE_DETECTED`.
- **Lifecycle API:** `GET /v2/registry/models`, `POST /v2/registry/promote` (`reliability_engineer`+, requires `human_approved=true`), `POST /v2/registry/rollback`. Verified atomically by `test_c203_atomic_promote_rollback_and_provenance` (old records preserve original `model_id`).

## 3. Honest Independent Evaluation: 5-Fold Stratified Block CV (`C204`, `n=2,205`)
Because the single historical `stage1` `test_ids` split (`n=282`) was inspected in prior phases, `scripts/run_c204_grouped_cv.py` ran **5-fold `StratifiedGroupKFold` over 40-cycle contiguous blocks with 5-cycle guard gaps** and disjoint block-grouped calibration splits (`c204_blocked_cv.json`):

| Model (238 Rich Stats, Disjoint Cal) | Macro-F1 (mean ± std) | Exact 4-Comp Acc | Cov @ Cal `<=5%` Thr | Out-of-Block Error @ Cal `<=5%` Thr | Accepted / Rejected |
|---|---:|---:|---:|---:|---:|
| `lr_238` | `0.8659 ± 0.0232` | `0.6235` | `5.83%` | `11.15%` *(misses 5%)* | `129 / 2,076` |
| `xgb_238` | `0.8897 ± 0.0329` | `0.6519` | `27.64%` | `6.37%` *(misses 5%)* | `612 / 1,593` |
| `lr_xgb_blend` | **`0.9081 ± 0.0351`** | **`0.7066`** | **`40.26%`** | `10.52%` *(misses 5%)* | `894 / 1,311` |

- **Critical Scientific Finding:** Calibration-tuned `<=5%` thresholds transferred to **`1.34–1.52%`** on the single inspected `test_ids` split, **but yielded `6.37–10.52%` out-of-block error across 5-fold blocked CV** (driven by Fold 2 distribution shift). Reporting only the `1.34%` split result would overstate reliability!
- **Weak `hydraulic_accumulator` Root Cause (`[90, 100, 115, 130]` bar pooled CM):** Adjacent pre-charge bands overlap physically (`100` bar recall `56.9%`, `122/399` predicted as `90` bar; `130` bar recall `74.3%`, `137/599` predicted as `115` bar).
- **Corruption Shift Check (Fold 0 `PS1–PS6` dropped):** `xgb_238` abstains **`440/440` (`0.0%` coverage)** at its calibration threshold.
- **Provenance Limit:** `UCI 447` originates from **one physical hydraulic test rig**; even blocked CV measures temporal/operating-block generalization, not cross-machine field generalization.
