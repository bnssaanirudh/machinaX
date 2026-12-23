# MachinaSense-X v1.0.0-rc1 Known Limitations

1. **Release Status (`v1.0.0-rc1`, not unqualified `v1.0.0`):** External qualification blockers remain open across `C01–C150` (`13 PARTIAL`, `1 BLOCKED`) and live cloud staging/Kubernetes runtime have not been provisioned.
2. **Unpatched Transitive Dependency (`pillow 13.0.0`):** `pip-audit` flags **`CVE-2026-137940` (`GHSA-rr9w-vmjp-9cg9`)** with `fix_versions=[]` on PyPI. Pulled transitively by `matplotlib`/`streamlit`; never imported in `src/`, `app/`, or `scripts/`. Explicit CI warning exception with `review-by 2027-01-31`.
3. **Offline vs Online Selective-Risk Gap (`C185`):** On `UCI 447`, the offline calibrated `LR+XGB+CNN1D` ensemble (`1.39%` exact error at `51.1%` coverage) and `XGBoost` (`1.52%` at `46.8%` coverage) beat the `<=5%` error target strictly on disjoint `calibration_ids` thresholds. However, the **currently served online bundle** remains `cnn1d_uci447@1.1.0` (`9.52%` error at `29.8%` coverage on `test_ids`). Additionally, because `UCI 447` `test_ids` were inspected during earlier phases, `C185` results are follow-on/exploratory rather than an untouched confirmatory benchmark; hydraulic accumulator `100` vs `115` bar remains the weakest class (`F1=0.43–0.45`).
4. **Load-Testing Tooling (`C181`):** `k6` and `locust` were not installed on the Windows host; benchmarks used multi-threaded `httpx` against a real TCP `uvicorn` server (`c=1..16`).
5. **In-Process Concurrency & Rate Limiting (`C182`, `C187`):** `ShardedTelemetryDispatcher`, `TelemetryInferencePipeline` locks, and `_SlidingWindowRateLimiter` are single-node in-memory primitives. Multi-replica horizontal scaling requires asset-partitioned ingress routing or external Redis/PostgreSQL advisory locks.
6. **External Hardware, Soak, Cloud & Dataset Blockers (`C01–C150`):**
   - `C87` (`BLOCKED`) / `C107`: No physical ARM64/Jetson/Linux IPC attached (host x86_64 only).
   - `C82` / `C104`: No authorized plant PLC (local Mosquitto `2.0.20` and OPC-UA loopback only).
   - `C108`: No uninterrupted 24-hour (`86,400 s`) soak run (`180 s` fault-injected and `900 s` preflights passed).
   - `C112`: `XJTU-SY` requires interactive cloud folder download without an unauthenticated direct archive URL.
   - `C138`: 5-service Docker Compose is **remotely verified** in CI (`51316857242`); Kubernetes manifests are **static-validated only**.
   - `C139`: Public cloud staging with TLS awaits owner authorization and budget confirmation.
7. **Scientific & Domain Boundaries:**
   - Unseen physical bearing generalization remains challenging (`Paderborn 31/31` multimodal `LR` macro-F1 `0.6243`, failing on 3/8 unseen bearings `K005`, `KA30`, `KI17`).
   - `CWRU` `LOLO` (`0.9891–1.0000`) is **load-disjoint**, NOT unseen-equipment validation.
   - Hydraulic cycle-end diagnosis is **not** prospective early warning (`early warning` evaluated solely on longitudinal `C-MAPSS`/`PHM2012`/`IMS`).
   - Digital-twin counterfactuals are deterministic engineering heuristics (`validated_physical_forecast=false`); occlusion attributions are associative (`causal_claim=false`).
   - No safety certification, real-fleet field validation, or patentability/FTO assertion. `actuation_enabled=false`; `auto_work_order_created=false`.
