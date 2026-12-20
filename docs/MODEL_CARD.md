# MachinaSense-X Model Card (Multi-Cohort)

> **Qualification Profile Summary:**
> - `uci_hydraulic_447`: **Measured lab test-rig MVP + research evaluation** (NOT industrial field fleet; NOT safety-certified).
> - `external_vibration_cwru`: **Measured bearing test-rig cross-domain replication** (`28` official `.mat` files, load-disjoint `0→1→2→3 HP`, NOT unseen bearing units or field fleet).
> - `uci_ai4i_601`: **Synthetic tabular supplemental benchmark** (NEVER pooled with hydraulic metrics).
> - `nasa_cmapss`: **Simulated trajectory RUL via public GitHub mirror** (`FD001–FD004`, `707` test engines; official `data.nasa.gov` timed out initially and returned HTTP `403` on re-probe; NEVER call field validation).
> - `external_vibration_paderborn`: **BLOCKED** (Zenodo `RemoteProtocolError` after `27.4/173.9 MB` on `K001.rar`; replaced by CWRU for `C61`/`C65`).
> - **Docker local stack:** Verified (`api` & `dashboard` `healthy`, non-root `uid=10001`), live-serving verified immutable `cnn1d_uci447@1.1.0` `ModelBundle` (`temp_scale_v1_1_reg`, `:ro` mount). **Edge hardware / industrial site:** Local host CPU benchmark only.

## 1. Intended Use & Hard Prohibitions

- **Intended use:** Cycle-end operator advisory diagnosis on completed 60-second hydraulic test-rig cycles (`cooler_condition`, `valve_condition`, `pump_leakage`, `hydraulic_accumulator`) with uncertainty, quality flags, and explicit `UNKNOWN` abstention.
- **NOT intended for:** Early failure warning (contemporaneous classification only), autonomous equipment actuation/shutdown, safety-critical certification, unsupervised retraining, or cross-machine deployment without independent re-validation.

## 2. Training / Evaluation Cohorts & Splits

- **UCI Hydraulic Systems (447):** 2,205 measured cycles × 60 s, 17 multi-rate channels (`PS1–6, EPS1` @ 100 Hz; `FS1–2` @ 10 Hz; `TS1–4, VS1, CE, CP, SE` @ 1 Hz).
  - Blocked guard-gap split (`block_size=20, guard_gap=2`, hash `f87d7eb20655...`): Train `1,128` (61 blocks), Val `263` (17), Cal `264` (16), Test `282` (17); `268` guard cycles dropped.
  - `stable_flag` is strictly target-side metadata (never input).
- **UCI AI4I 2020 (601):** 10,000 synthetic tabular rows, 6 process features (`Type, Air T, Proc T, RPM, Torque, Tool wear`). Excludes `UDI, Product ID, Machine failure, TWF, HDF, PWF, OSF, RNF`.

## 3. Known Failure Modes & Honest Negative Findings

1. **Classical baselines outperform compact single-seed neural models on UCI 447:** Logistic regression (`0.8737` mean macro-F1), HGB (`0.8532`), and RF (`0.8374`) exceeded `cnn1d` (`0.7616`), `tcn` (`0.6450`), and `gru` (`0.6184`) under guard-gapped block splits (`1,128` train cycles).
2. **Quality-gated fusion tradeoff:** On clean test data, `concat` outperformed `quality_gated` fusion. Under severe artificial shift/corruption (noise, drift, clipping, 6-channel loss, jitter), `quality_gated` reduced AURC in seed-42 exploratory evaluation. Refer to `artifacts/runs/matrix_uci447_3seed/matrix_summary.json` for 3-seed paired block-bootstrap CIs.
3. **Near-separable temperature scaling collapse (fixed in v1.1):** Unregularized `t_min=0.05` collapsed `cooler_condition` temperature to `0.05`, inflating test NLL (`0.189 → 1.426`). Mitigated via `t_min=0.35, reg_lambda=0.01`.
4. **AI4I `small_mlp` vs tuned `balanced_pytorch_mlp`:** Unweighted `sklearn.MLPClassifier` (`small_mlp`) collapsed (`PR-AUC=0.0274`, `1,922` FA; preserved in `ai4i_summary_v1_historical.json`). Train-only `pos_weight` BCE `balanced_pytorch_mlp` achieved **`PR-AUC=0.7974`, `F1=0.7385`, `14` FA** (exceeding HGB `0.7776` and RF `0.7178`).
5. **C-MAPSS conformal exchangeability catch:** `mode="last"` (`RUL=0` on training trajectories) severely under-covered truncated mid-life test engines (`cov=0.26–0.53`; preserved in `cmapss_summary_v1_last_cycle_bug.json`). Switching to `mode="random_truncation"` restored valid conservative coverage (`0.961–1.000`) but yields wide intervals (`154–370` cycles) due to uncapped early-life residuals vs `train_rul_cap=125`.
6. **Quality-augmented fusion tradeoff (`v1.1` → `v1.2` → `v1.3`, 3 seeds):**
   - `v1.2` (`aug_prob=0.65`, 12 ep) slashed shift AURC (`bias_drift_1_0` `concat` F1 `0.263→0.674`; `compound_sev_0_8` `quality_gated` AURC `0.885→0.390`) at the cost of clean F1 (`0.826→0.719`, `qg` `0.693→0.600`).
   - **`v1.3` (`aug_prob=0.30`, 24 ep) closed the gap:** `quality_gated` clean F1 jumped **`0.693 → 0.802`** (matching `concat` `0.804` with 30% fewer params), `missing_6ch` AURC `0.504 → 0.352` (beating `concat` `0.484`), `noise_0_5` AURC `0.367` (beating `mask_only` `0.441`), `bias_drift_1_0` AURC `0.327` (beating `mask_only` `0.430`), while `concat` led clean AURC (`0.172`) & compound AURC (`0.447`).
7. **CWRU load-disjoint vs unseen-fault-diameter collapse & spectral recovery (3 seeds):** Load-disjoint (`0→3 HP`, recurring fault diameters) scored `0.9340 ± 0.0595` (HYD→CWRU transfer `0.9626 ± 0.0238`, `+0.0286`, NLL `0.195→0.111`, ECE `0.033→0.016`; seed `42` dipped `0.9430` vs `0.9797`). **Unseen fault diameter (`0.007" → 0.014"`) collapsed raw time-domain 1D-CNN to `0.4390 ± 0.0344` (`-0.495`)**, proving load-disjoint splits must NOT be misrepresented as unseen-unit generalization. Replacing raw time-domain waveforms with **per-window RMS-normalized kurtosis/skew/crest + 16 FFT bands + 8 low-freq rectified-envelope bands** (`cwru_severity_spectral.json`) substantially recovered unseen-severity generalization: **`spectral_logistic` `0.5662` (`+0.1272`, bal acc `0.5672`)** and **`spectral_rf` `0.7462` (`+0.3072`, bal acc `0.7547`)**.
8. **C-MAPSS locally-weighted conformal & GRU comparator (`FD001–FD004`):** Normalizing residuals by `(1 + yhat/40)` on `RUL ≤ 145` cut interval widths **49%–80%** (`FD001` `190.7→77.8` @ `cov=0.950`; `FD002` `153.9→71.0` @ `0.857`; `FD003` `370.3→74.2` @ `0.940`; `FD004` `178.1→91.3` @ `0.883`). Compact `FD001` `GRU` (`6,113` params) achieved RMSE `20.58` (vs HGBR `19.86`).
9. **Thread-safety & RSS stabilization:** Fixed FastAPI worker-thread SQLite audit drop (`check_same_thread=False` + `RLock`); `torch.set_num_threads(1)` cut 500-cycle sustained stream RSS delta **`+609.9 → +8.1 MB`** and e2e p99 **`174.5 → 75.3 ms`** (`17.1 cycles/s`, `500/500` verified chain).
10. **Independent group scarcity:** `cooler_condition` has only 3 macro-runs overall; high lag-1 autocorrelation (`r ≤ 0.999934`). Block bootstrap covers only 17 test blocks.
11. **Subgroup asymmetry:** Stage III seed-42 `quality_gated` accuracy differed sharply between `stable_flag=0` (`0.175`, `n=137`) and `stable_flag=1` (`0.766`, `n=145`), illustrating covariate/operating-condition sensitivity.
12. **Quantization slowdown:** Dynamic INT8 (`Linear` layers) was ~5× **slower** than FP32 eager on local CPU (`1.968 ms` vs `0.397 ms` p50). Retain FP32 eager.

## 4. Reject Conditions & Privacy / Operational Risk

- Mandatory abstention (`UNKNOWN`): all sensors missing (`ALL_SENSORS_MISSING`), mean valid fraction `< 0.35`, flagged channel ratio `> 0.65`, stale evidence, or confidence below calibration-derived threshold.
- Privacy: Test-rig sensor data carries no PII. Logs and `/v1/metrics` suppress raw sensor arrays (`raw_payload_exposed=false`). Use pseudonymous `work_unit_id`s in industrial pilots.
