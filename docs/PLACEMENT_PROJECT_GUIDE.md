# MachinaSense-X Placement Project Guide (`v0.4.0-rc1`)

## 1. Elevator Pitch (30 Seconds)
MachinaSense-X is an **uncertainty-aware, strictly read-only industrial fault-diagnosis and prognostics platform**. Instead of always outputting a confident guess on noisy or disconnected sensors, it validates multi-rate sensor streams, checks train-calibrated data quality, calibrates neural probabilities on a disjoint split, abstains as **`UNKNOWN`** when evidence is insufficient, seals every prediction with a SHA-256 evidence digest, persists multi-tenant diagnostics and human-reviewed alert audit trails across SQLite/TimescaleDB, and surfaces everything in a live React 18 / TypeScript / FastAPI command center.

## 2. Core Technical Differentiators to Highlight
1. **Honest scientific rigor (no cherry-picking):** Classical `logistic_regression` (`0.8737` on UCI 447; `0.6243` on untouched Paderborn `31/31` real bearings) beats compact neural models (`cnn1d` `0.7616`; `fusion_concat` `0.8258`; `chronos-t5-tiny` `0.4640`) and is explicitly retained rather than hidden.
2. **Real bug-hunting stories:**
   - Caught **`ProspectiveEarlyWarningMonitor` line-85 bug (`C156`)** that falsely counted early false alarms (`RUL > 0`) as true detections, fixed it, and recomputed `FD001–FD004`.
   - Caught **`torch.set_num_threads(1)`** allocator bloat cutting 500-cycle RSS growth from **`+609.9 MB → +8.1 MB`**.
   - Caught **`pg_repository.py` `NOW()` bug** defeating `ON CONFLICT DO NOTHING` idempotency; fixed with `to_timestamp(%s)`.
   - Caught **`Bandit` `6` `B614` (`torch.load weights_only=False`)** issues → fixed to `weights_only=True` (`0` med/high).
   - Caught **`Salesforce/moirai-1.1-R-small`** license mismatch (`cc-by-nc-4.0`, not `Apache-2.0`).
3. **End-to-end systems depth:** Python 3.12, PyTorch, ONNX Runtime (`0.369 ms` p50), scikit-learn/XGBoost, FastAPI, Pydantic v2, SQLite WAL + PostgreSQL/TimescaleDB (`pg_dump`/`pg_restore`), `paho-mqtt` + `asyncua` X.509 TLS, Prometheus/Grafana, React 18 + TS + Vite + Recharts, Docker Compose, hardened K8s manifests, GitHub Actions CI (`50803014697` & `50803014419`).

## 3. Verified Headline Metrics (Strict Per-Dataset Scope — Never Pooled!)
- **UCI Hydraulic 447 (`real_lab_rig`, 2,205 cycles):** `LR 0.8737`, `GBR 0.8532`, `RF 0.8423`, `XGB 0.8365`, `fusion_concat 0.8258`, `cnn1d@1.1.0 0.7616` (`ONNX FP32 178.7 KB`, `p50 0.369 ms`).
- **Paderborn `31/31` (`CC BY 4.0`, `2,480` `.mat`):** Study A untouched 8 real bearings → `LR 0.6243` (CI `[0.2471, 0.8875]`, `5/8` perfect, `3/8` near `0%`); Study B art→real → `MLP 0.5737`; `KB` compound → `0%` `UNKNOWN` (honest open-set limit); `chronos-t5-tiny` (`8M`) → `0.4640`.
- **IEEE PHM 2012 / PRONOSTIA (`real_lab_rig`, `6→11` bearings):** `RF` ensemble score **`0.1966`** (seed mean `0.1734 ± 0.0265`) vs naïve `0.0214`; `10/11` early warning (`26/26` FA from `Bearing2_3`).
- **Official NASA IMS (`9,464` snapshots, 3 runs):** `4/4` detected (`194.25 hr` lead, primary `p99.5` `FA=0.1477` from Set 1 `1.0309×`; secondary `1.5×` → `4/4`, `0.0` FA).
- **Official NASA C-MAPSS (`13/13` SHA-256, `simulated_trajectory`):** Post-`C156` early warning `100%` detect, median lead `34–45` cycles, `FA=0.0028–0.0118`/healthy cycle.
- **Reliability & Security:** `900.4s` (15-min, `67,346` ev) + `180s` `Z13` fault-injected (`16,867` sent, `0` dropped, steady `p99=8.43 ms`, hash chain OK); `0` med/high Bandit; `160`-ticket register (`146 DONE / 13 PARTIAL / 1 BLOCKED`).

## v0.5 Phase XVIII Update (`C171–C180`, Double-Green Remote CI `c0e7f46`)
- **Remote CI Verified:** Standard CI [`51311864619`](https://github.com/bnssaanirudh/machinaX/actions/runs/51311864619) (`14/14` PASS) and Live Services CI [`51311864620`](https://github.com/bnssaanirudh/machinaX/actions/runs/51311864620) (`9/9` PASS, incl. real `timescale/timescaledb:2.17.2-pg16` migrations `001`–`004`, `OutboxEventWorker` `FOR UPDATE SKIP LOCKED`, `pg_dump`/`pg_restore`, Mosquitto `2.0.20`, and 5-service prod Compose restart persistence).
- **One-Command Demo:** `.\scripts\demo_start.ps1` (Windows) / `./scripts/demo_start.sh` (Linux) — 11 interactive views, `19/19` live headless Chromium Playwright E2E checks passing.
