# Technical Interview Questions & Defensible Answers — MachinaSense-X

1. **Q: Why did a simple Logistic Regression beat your deep-learning models on UCI Hydraulic 447 (`0.8737` vs `0.7616–0.8258`) and Paderborn `31/31` (`0.6243` vs `0.39–0.52`)?**  
   **A:** On compact, fixed-window laboratory datasets (`1,128` train cycles; `6` train bearings in Paderborn Study A), engineered domain statistics (RMS, kurtosis, crest factor, FFT/envelope bands, slopes) inject strong inductive bias with far fewer parameters than CNN/Transformer/Chronos backbones, resisting overfitting across unseen physical bearings. Deep models are useful where raw waveforms, missing-channel masks, or end-to-end representation learning matter, and we retain classical models whenever they outperform.

2. **Q: How do you prevent data leakage in time-series diagnostics and prognostics?**  
   **A:** Four layers: (1) group/block splits with guard gaps frozen **before** preprocessing (`uci_hydraulic_447` contiguous blocks; `cmapss` by engine; `paderborn` by physical bearing; `ims` by run); (2) train-only scaling & quality bounds; (3) explicit forbidden-column validators rejecting target/metadata keys (`stable_flag`, `rul`, etc.); (4) causal-only rolling baselines & monotonic RUL checks (unit-tested in `test_c160_golden_path.py` after catching our real `C156` bug).

3. **Q: Walk through a real production bug you found and fixed.**  
   **A:** Three concrete examples: (a) `ProspectiveEarlyWarningMonitor` line 85 had `or first_idx is not None and float(rul_e[first_idx]) > 0`, which counted early false alarms (`RUL=250`) as true detections; (b) `pg_repository.py`'s `insert_telemetry_idempotent()` omitted `ingest_time`, causing PostgreSQL `NOW()` to break `ON CONFLICT DO NOTHING`; (c) PyTorch multi-threading leaked `+609.9 MB` RSS across 500 cycles inside FastAPI worker threads — fixed by `torch.set_num_threads(1)` (`+8.1 MB`).

4. **Q: Why didn't dynamic INT8 quantization speed up your model?**  
   **A:** Our `CompactCNN1D` is tiny (`~180 KB`). On x86_64 CPU without INT8-optimized conv kernels for that shape, dequant/requant overhead made dynamic INT8 **`7.9×` slower** (`2.90 ms` vs `0.369 ms` FP32) and degraded logits (`max_abs_diff = 0.450`). Always measure, never assume.

5. **Q: Why did your closed-set Paderborn model fail to abstain on compound `KB23/KB24/KB27` faults?**  
   **A:** Compound inner+outer damage activates features similar to single-fault classes learned during training, producing overconfident closed-set softmax scores (`0.74–0.87`) and `0.0%` `UNKNOWN` abstention. Confidence thresholds alone cannot reliably detect out-of-taxonomy novelty — energy/OOD detectors or multi-label heads are needed.

6. **Q: How does your system guarantee tenant isolation and idempotency?**  
   **A:** JWT carries `tenant_id` and `role`; server handlers enforce `_assert_tenant()` (returning `403`/`404` on cross-tenant access), SQL primary keys/FKs include `tenant_id`, and `(tenant_id, asset_id, sensor_id, sequence)` deduplicates retries atomically alongside `outbox_events`.
