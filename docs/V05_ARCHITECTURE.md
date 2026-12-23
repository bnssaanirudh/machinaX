# MachinaSense-X v0.5 Architecture (Phase XVIII, `C171–C180`)

## System Overview
```text
Read-Only Telemetry (MQTT / OPC-UA / Replay / CSV / JSON)
        │
        ▼
TelemetryInferencePipeline (C152 / C174)
  ├── future-skew rejection & watermark drop (allowed_lateness_s)
  ├── per-(tenant, asset) mutual exclusion & idempotent window_id
  ├── explicit 60s hydraulic cycle contract (require_full_duration)
  └── quality_flags masking & snapshot-before-clear recovery
        │
        ▼
DiagnosticService (C151 / C157, cnn1d_uci447@1.1.0 SHA-256 verified)
  ├── antialias resampling + train-only ChannelScaler
  ├── QualityMonitor + TemperatureCalibrator + SelectivePolicy
  ├── real 17-ch L1 occlusion sensitivity (causal_claim=false)
  └── canonical PredictionRecord (per_channel included BEFORE .sealed())
        │
        ├──► ReliabilityAwarePolicy (C171): NORMAL | WATCH | DEGRADED | UNKNOWN
        │     └── integrates missingness, clipping, confidence, entropy, drift z-shift
        ├──► Persistent Storage (SQLite WAL / PostgreSQL 001–005)
        │     ├── telemetry_points, diagnostics, alerts, alert_audit_log
        │     ├── revoked_tokens, governance_models, operator_feedback, reliability_experiments
        │     └── digital_twins, maintenance_records, incident_reports
        ├──► DigitalTwinAsset (C175–C177): measured component state (never overwritten by sims!)
        ├──► Maintenance Advisory Engine (C178): deterministic, human_review_required=true
        └──► Incident & CMMS Advisory Export (C179): auto_work_order_created=false
```

## Key Design Decisions & Trade-offs
- **Cross-Platform Immutable Bundle Integrity (`A01`):** `.gitattributes` (`artifacts/registry/** -text`) preserves historical `cnn1d_uci447@1.1.0` digest `7b318a7c0adb...` byte-for-byte across Windows/Linux/Docker; `write_canonical_json_lf()` standardizes *future* bundles on Unix LF.
- **Per-Asset Locking & Idempotency (`C174`):** `O(C * W)` bounded channel buffers (`max_samples_per_channel=2000`), per-`(tenant, asset)` `threading.Lock` preventing concurrent double-inference of the same cycle, and deterministic `win_<sha256[:16]>` deduplication. Single-process locks; horizontal scaling partitions by `asset_id` hash or Postgres advisory locks.
- **Drift-Aware Selective Policy (`C171`):** Closes the `G17` OOD overconfidence blind spot (`gaussian_noise`/`bias_drift` where `valid_frac=1.0`) without conflating covariate shift with physical failure (`drift_is_physical_fault=false`).
- **2nd-Cycle Confirmation Timestamping (`C173`):** Eliminates the 1-cycle lookahead leak in `ProspectiveEarlyWarningMonitor` by timestamping `(i, i+1)` alerts strictly at `confirm_idx = i + 1` and calibrating hazards on disjoint engines.
- **2D SVG Topology (`C176`):** Interactive React SVG keeps bundle growth minimal (`+12 kB` app chunk) and avoids heavyweight 3D WebGL dependencies while clearly rendering component health, uncertainty, and sensor-to-component edges.
- **Safety Boundaries:** `actuation_enabled=false`, `auto_work_order_created=false`, `causal_claim=false`, strict tenant scoping, and zero silent mock fallback.
