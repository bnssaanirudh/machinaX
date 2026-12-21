# MachinaSense-X Experiment Protocol vNext (W28)

**Protocol ID:** `MSX-PROTO-VNEXT-2026-12-21`  
**Classification:** Existing UCI Hydraulic 447 held-out test (`f87d7eb20655...`) has been inspected across prior rounds — **all further UCI 447 comparisons are strictly `EXPLORATORY`, NOT confirmatory.** Confirmatory evaluation requires an untouched external bearing unit cohort (`Paderborn` / `XJTU-SY` / full `PHM2012` / `IMS`).

## 1. Hypotheses & Primary Endpoints
- **H1 (Classical vs compact neural on clean multi-rate cycles):** Classical feature models (`LR`, `RF`, `HGB`, `XGB`) match or exceed compact temporal neural models (`1D-CNN`, `GRU`, `TCN`, `InceptionTime`, `Transformer`) on clean 1,128-cycle UCI 447 splits. Primary endpoint: 4-head mean macro-F1 (3 seeds `17, 42, 88`).
- **H2 (Quality-aware fusion under shift):** Quality/mask-aware fusion with augmentation (`v1.3`) lowers AURC under severe synthetic corruption (`missing_6ch`, `noise_0_5`, `bias_drift_1_0`) vs plain concatenation, and all-missing forces `UNKNOWN`.
- **H3 (Robust context vs raw context):** Clamped median/IQR context eliminates the raw-context shift penalty observed in `C117` v1 (`-0.1030`), evaluated honestly against both `v1_no_context` and `v2_no_context`.
- **H4 (Longitudinal prognostics & early warning):** On engine-disjoint NASA C-MAPSS (`FD001–FD004`), ML regressors (`HGBR`, `GRU`) beat naïve mean/median baselines on RMSE/MAE, and causal hazard monitoring reports detection rate, lead-time IQR, false alerts per healthy cycle, and fraction of engines with ≥1 early false alert together.

## 2. Frozen Controls & Non-Negotiable Rules
- Seeds: `17, 42, 88` minimum (report all seeds, never cherry-pick).
- Zero target/metadata leakage (`stable_flag`, AI4I outcome flags, future RUL endpoints).
- Negative findings preserved verbatim (`C117` v1/v2, `INT8` slowdown, CWRU `0.007"→0.014"` collapse, C-MAPSS `15%–34%` early FA engine rate).
- No cross-dataset pooled headline score.
