# MachinaSense-X Formal Experimental Protocol (v1.1.0)

**Protocol ID:** `MSX-PROTO-2026-12-20-v1.1`  
**Status:** Exploratory-to-confirmatory-documented protocol (seed 42 was inspected during Stage I–III development; seeds 17 and 88 were added for multi-seed variability assessment under the frozen blocked split without retuning hyperparameters on held-out test).

## 1. Research Questions (RQs)

- **RQ1 (Core MVP):** Does a compact multi-task neural model (`cnn1d`, `gru`, `tcn`) improve held-out physical-rig fault/severity diagnosis over strong classical baselines (`logistic_regression`, `random_forest`, `gradient_boosting`) on identical frozen splits?
- **RQ2 (Robustness / Fusion):** Under controlled artificial sensor corruptions (missing channels, packet drop, additive noise, clipping, bias drift, burst loss, compound failure, all-missing), does quality-gated per-sensor fusion reduce diagnostic risk at matched coverage (AURC) compared to `concat` and `mask_only` pooling?
- **RQ3 (Calibration & Selective Decisions):** Can calibration-only temperature scaling and selective abstention reduce accepted-set error rate while preserving meaningful coverage and rejecting all-missing inputs?
- **RQ4 (Optional Separate Tasks):** How do separate non-pooled cohorts perform — synthetic tabular AI4I 2020 (excluding ID/outcome leakage flags) and simulated C-MAPSS RUL (engine-level splits, currently BLOCKED for real download)?
- **RQ5 (Compute / Edge Feasibility):** What are actual measured local CPU batch-1 latency (p50/p95/p99), RSS, model size, export parity (`torch.export.pt2`), and FP32 vs dynamic INT8 tradeoffs?

## 2. Dataset, Grouping, and Split Freeze

- **Primary dataset:** UCI Hydraulic Systems (dataset 447), `real_lab_rig`, 2,205 cycles × 60 s, 17 native-rate channels (`100/10/1 Hz`).
- **Frozen split hash (SHA-256):** `f87d7eb206559cfb91fdd52b76b403240a024ab8df69b7cfd419be3f3558efdb`
- **Grouping policy:** `contiguous_block_guard_gap_b20_g2` (block size = 20 cycles, guard gap = 2 boundary cycles dropped between distinct splits).
  - Train: 1,128 cycles (61 blocks)
  - Validation: 263 cycles (17 blocks)
  - Calibration: 264 cycles (16 blocks)
  - Held-out Test: 282 cycles (17 blocks)
  - Dropped guard cycles: 268
- **Target isolation:** `stable_flag` is strictly target-side metadata (never an input or head).
- **Important limitation:** Dataset lacks explicit independent physical rig-run IDs; `cooler_condition` contains only 3 contiguous macro-runs overall. Sub-block splitting measures temporal block generalization, NOT cross-rig or field-fleet generalization.

## 3. Seeds, Matched Budgets, and Protocol Update Log

- **Predefined seeds:** `17, 42, 88` (all seeds reported; never cherry-pick best seed).
- **Matched deep budget:** `target_len = 60`, `epochs = 12`, `batch_size = 32`, `lr = 3e-3`, `AdamW(weight_decay=1e-4)`.
- **Protocol update v1.0 → v1.1 (post-Stage III seed-42 calibration audit):**
  - Historical Stage III seed-42 run (`artifacts/runs/stage3_uci447_seed42/`) used `t_min=0.05, reg_lambda=0.0`, which collapsed `cooler_condition` temperature to `T=0.05` and spiked test NLL from `0.189` to `1.426` due to near-separability on the calibration split.
  - v1.1 adds `t_min=0.35, reg_lambda=0.01` (`log(T)^2` penalty) strictly as a numerical safeguard; the historical v1.0 artifact is retained unmodified for auditability.
- **Protocol update v1.1 → v1.2 (train-only domain-randomized quality augmentation, post-v1.1 exploratory comparison):**
  - Executed separately into `artifacts/runs/matrix_uci447_v12_aug/v12_aug_summary.json` (never overwriting v1.1 matrix).
  - Applies random train-only sensor corruptions (`ch_drop`, `packet_drop`, `noise`, `bias_drift`, `burst`, `aug_prob=0.65`) with live recomputed quality vectors on the identical frozen split (`f87d7eb20655...`), 3 seeds (`17, 42, 88`), 12 epochs.
  - Also records exploratory C-MAPSS conformal fix (`mode='last'` → `mode='random_truncation'`, preserving `cmapss_summary_v1_last_cycle_bug.json`), AI4I `balanced_pytorch_mlp` (preserving `ai4i_summary_v1_historical.json`), and official CWRU 12 kHz load-disjoint transfer study (`0→1→2→3 HP`, `artifacts/runs/stage7_cwru_transfer/`).
- **Protocol update v1.2 → v1.3 (balanced curriculum augmentation + longer schedule, 3 seeds):**
  - Executed separately into `artifacts/runs/matrix_uci447_v13_bal/v13_summary.json` (`aug_prob=0.30, epochs=24`, identical frozen split `f87d7eb20655...`, seeds `17, 42, 88`).
  - Also records C-MAPSS locally-weighted capped-145 conformal vs unscaled + FD001 causal GRU (`artifacts/runs/stage4_cmapss/cmapss_advanced.json`), and CWRU unseen-fault-diameter severity-disjoint check (`0.007"→0.014"`, `artifacts/runs/stage7_cwru_transfer/cwru_severity_disjoint.json`).

## 4. Metrics, Uncertainty, and Multiple Comparisons

- **Primary diagnostic metrics:** Per-component macro-F1, mean macro-F1 (4 components), balanced accuracy, exact multi-component match accuracy, confusion matrices, and support counts.
- **Calibration & selective metrics:** NLL, Brier, ECE (10 equal-width bins), reliability bins, coverage, accepted exact error rate (abstentions NEVER counted as correct), AURC.
- **Uncertainty:** Paired block-level bootstrap (1,000 resamples across the 17 held-out test blocks — never sample-wise IID bootstrap across correlated cycles) with Holm-Bonferroni adjustment across planned pairwise comparisons.
- **Negative leakage controls:** Shuffled training labels (expected mean macro-F1 < 0.35) and shuffled quality channel ordering under `noise_0_5`.
- **Stop criteria:** Stop or downgrade claim whenever 95% block-bootstrap CI overlaps zero, independent group count is insufficient, or independent recomputation mismatches stored metrics beyond `1e-6`.
