# Preregistered Full Paderborn Bearing Protocol (Z06 / Z11 / C111 / C120)

**Status:** Frozen **BEFORE** evaluating any newly downloaded Zenodo `15845309` bearing (`CC BY 4.0`).  
**Previously Inspected 9 Bearings (NOT reused as confirmatory test):** `K001, K002, K004, KA04, KA15, KA16, KI04, KI14, KI16`.

## 1. Exact Zenodo `15845309` Bearing Taxonomy (31 / 32 Official PU Bearings)
*(Official PU dataset contains 32 bearings; `KA08` is absent from Zenodo record `15845309`.)*

- **Healthy (6):** `K001, K002, K003, K004, K005, K006`
- **Real Outer-Ring Damage (5):** `KA04, KA15, KA16, KA22, KA30`
- **Real Inner-Ring Damage (6):** `KI04, KI14, KI16, KI17, KI18, KI21`
- **Real Compound Damage — Inner + Outer (3, held out separately!):** `KB23, KB24, KB27`
- **Artificial Outer-Ring Damage (6):** `KA01, KA03, KA05, KA06, KA07, KA09`
- **Artificial Inner-Ring Damage (5):** `KI01, KI03, KI05, KI07, KI08`

## 2. Three Non-Overlapping Bearing-Disjoint Studies (Zero Cross-Bearing Leakage)

### Study A — Primary Untouched Real-Damage Confirmatory Test
- **Train (6 bearings):** `K001, K002, KA04, KA15, KI04, KI14` *(all from previously inspected pool)*
- **Calibration / Val (3 bearings):** `K004, KA16, KI16` *(temperature scaling & selective threshold fit strictly here — never test!)*
- **Untouched Confirmatory Test (8 bearings — NEVER inspected prior to Z06):**
  - Healthy: `K003, K005, K006`
  - Real Outer: `KA22, KA30`
  - Real Inner: `KI17, KI18, KI21`

### Study B — Artificial → Real Damage Domain-Shift Study
- **Train (14 bearings):** `K001, K002, K003` + `KA01, KA03, KA05, KA06, KA07, KA09` + `KI01, KI03, KI05, KI07, KI08`
- **Calibration / Val (5 bearings):** `K004, KA04, KA15, KI04, KI14`
- **Real-Damage Test (8 bearings):** `K005, K006, KA16, KA22, KA30, KI16, KI17, KI18, KI21` (9 real-damage/healthy bearings; note `K005/K006/KA22/KA30/KI17/KI18/KI21` untouched).

### Study C — Unseen Compound-Damage Stress Audit (`KB23, KB24, KB27`)
- Evaluated strictly as an **out-of-taxonomy** stress set using Study A's trained model (never coerced into single-fault headline accuracy!). Reports predicted distribution and selective `UNKNOWN` abstention rate.

## 3. Matched Models, Modalities, Seeds & Prespecified Corruptions (`Z11`)
- **Seeds:** `(17, 42, 88)`
- **Tabular spectral/envelope/context pipelines (`62` features):**
  - Modalities: `vib_only` (`0:18`), `cur_only` (`18:54`), `multimodal_62` (`0:62`)
  - Models: `majority`, `logistic_regression`, `random_forest`, `hist_gbr`, `xgboost`, `compact_mlp`
- **Anti-aliased `4 kHz` `3×2048` waveform fusion comparators (`Z11`):**
  - `wf_equal_pool` (equal-weight per-channel 1D-CNN pooling)
  - `wf_mask_only` (mask-normalized per-channel gating)
  - `wf_quality_gated` (mask + signal-quality gated fusion with explicit all-missing `UNKNOWN` guarantee)
  - `wf_residual_concat` (direct concatenated per-channel encoders)
- **Prespecified Artificial Shift Suite (applied ONLY to Study A untouched test bearings):**
  1. `clean`
  2. `missing_vibration` (channel 0 zeroed + mask=0)
  3. `missing_currents` (channels 1 & 2 zeroed + mask=0)
  4. `gaussian_noise_0_5` (σ = 0.5 additive Gaussian noise on RMS-normalized signals)
  5. `clipping_1_5sigma` (hard clip at ±1.5)
  6. `bias_drift_1_0` (+1.0 bias shift on vibration channel)
  7. `all_missing` (all masks=0 — MUST trigger `UNKNOWN` abstention 100.0%!)

## 4. Primary Metrics & Honest Reporting Rules
- Macro-F1, balanced accuracy, per-bearing accuracy breakdown, confusion matrix, NLL, Brier, ECE (10 bins), AURC, selective risk/coverage (threshold fitted strictly on `val`), and paired bearing-level bootstrap 95% CI where feasible.
- **No pooling** with CWRU, UCI Hydraulic 447, PHM2012, NASA C-MAPSS, or AI4I.
- Retain every negative finding verbatim (e.g., if `logistic_regression` or `wf_equal_pool` beats `wf_quality_gated`).
