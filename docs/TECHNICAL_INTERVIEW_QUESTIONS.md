# MachinaSense-X — Technical Interview Questions (Quick Index)

> The complete **80 numbered project-specific Q&As** (spanning OOP/SOLID, Backend/REST, ML/Calibration, Full-Stack, Database, Distributed Systems, Security, System Design, Performance, and DevOps/MLOps) **plus the Phase XXI (`v1.0.0-rc3`) 10-point interviewer walkthrough** live in [TECHNICAL_INTERVIEW_GUIDE.md](TECHNICAL_INTERVIEW_GUIDE.md).

## Top 12 Rapid-Fire Questions Every Interviewer Will Ask

1. **Why didn't you just use deep learning for everything?**
   On `1,128` structured 60 s cycles (`UCI 447`), engineered 238 summary features favor tree/linear models (`XGB` `0.876`, `blend` `0.908` CV vs `CNN1D` `0.762`). Promoting `ensemble_uci447@1.0.0` combines tabular accuracy with CNN1D waveform sensitivity.
2. **How did you catch your own optimistic ML metric?**
   `C204` / `C211` ran 5-fold stratified 40-cycle-block CV with `gap=5` (`n=2,205`). Single-split `1.34%` error turned out to be `6.37–10.52%` out-of-block due to Fold 2 concentrating `121` samples of `115`-bar `hydraulic_accumulator`!
3. **Why does your system abstain (`UNKNOWN`) instead of outputting argmax?**
   On missing/corrupted/drifted inputs, confident wrong diagnoses erode operator trust faster than abstaining. `PS1–PS6` dropout triggers `440/440` (`100%`) abstention.
4. **How did you eliminate `pickle`/`joblib` security risk?**
   Pure canonical LF JSON for LR coefficients/scaler, native XGBoost JSON boosters (`inplace_predict()`), and `torch.load(..., weights_only=True)` for CNN1D — verified zero `.pkl`/`.joblib` files by pytest.
5. **What concurrency bug did you catch in real multi-process testing?**
   Two OS `uvicorn` processes booting simultaneously hit `SQLITE_BUSY` inside `PRAGMA journal_mode=WAL` (ignores `busy_timeout`), then raced on `demo_admin` seeding (TOCTOU). Fixed with bounded WAL retry + unique-constraint guard.
6. **How do you prevent two replicas from clobbering each other's model promotion?**
   `model_registry_state` table with atomic CAS (`generation == expected_generation`, stale writes → `409 Conflict`), global-`admin`-only RBAC (`403` for tenant `reliability_engineer`), and `model_governance_audit`.
7. **Why did you refuse to claim "distributed exactly-once"?**
   A crash after side effect but before commit/ACK causes redelivery. True guarantee is **at-least-once delivery + idempotent deduplication** (`telemetry_points` PK, `idx_diagnostics_unique_sample`, `FOR UPDATE SKIP LOCKED` outbox).
8. **How did you cut HTTP replay latency and then cut memory by `59.9%`?**
   Step 1 (`C206`): cycle cache + batched 17-ch occlusion + single-tx batch WAL (`902 → 146 ms` p50, CNN1D). Step 2 (`C214`): discovered full `.npz` cache ballooned RSS to `788.8 MB`; replaced with bounded `LRU(16)` decimated dicts (`→ 316.4 MB`, `-59.9%`) + XGB `inplace_predict()` (`44.7 → 32.3 ms`).
9. **What bug did adding `idx_diagnostics_unique_sample` uncover?**
   Interactive `/replay-recorded` used `int(time.time())` for `sample_id`, colliding under `c=4` load (`errors=1/5/6`). Fixed with ms timestamp + 6-hex nonce (`errors=0`).
10. **How did you remove `CVE-2026-137940` (`pillow 13.0.0`) from production without ignoring it?**
    Separated `Dockerfile.api` (no `streamlit`/`matplotlib`), wired `infra/docker-compose.prod.yml` to build `Dockerfile.api`, and added a live CI assertion (`importlib.util.find_spec('PIL') is None`) inside the running Compose `api` container — while keeping the explicit warning on the legacy full image/dev venv.
11. **What subtle data-leakage bug did you fix in prognostics?**
    `ProspectiveEarlyWarningMonitor` timestamped 2-consecutive-cycle alarms `(i, i+1)` at `i` (1-cycle lookahead). Moving confirmation to `i + 1` + disjoint `cal_engines` Platt calibration cut `FD001` engine false alarms `0.15 → 0.00`.
12. **What are the top 3 real limitations of your system today?**
    (1) Single-rig `UCI 447` & unmet `<5%` out-of-block error target at `>=40%` cov, (2) in-process rate limiter & pipeline window buffers, (3) external prerequisites still open (`C87` physical edge, `C104` plant PLC, `C108`/`C216` 24h soak, `C138`/`C217` live K8s, `C139` cloud staging).
