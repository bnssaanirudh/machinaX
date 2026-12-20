# MachinaSense-X Threat Model & Safety Boundaries

## 1. Operational Safety Boundaries (Non-Negotiable)

- **Advisory only:** MachinaSense-X emits cycle-end operator advisory records. `actuation_enabled` is permanently `false`. It never commands PLCs, valves, pumps, motors, or emergency shutdown relays.
- **Contemporaneous, not early warning:** Diagnoses at the end of a completed 60-second hydraulic cycle classify current component state only; they do not predict future failures.
- **Mandatory abstention (`UNKNOWN`):** All-missing sensors, excessive sensor quality flags, stale evidence, or confidence below the calibration-derived threshold yield `abstain = true` and `predicted_labels = UNKNOWN` with explicit `reason_codes`.

## 2. Threat Surface & Mitigations

| Threat | Mechanism / Attack Vector | Implemented Control | Test / Verification | Remaining Risk |
|---|---|---|---|---|
| **ZipSlip / Symlink / Zip Bomb** | Malicious dataset archive escaping extraction root | `safe_extract_zip` rejects `..`, absolute/drive prefixes, Unix symlinks, excessive file count/bytes/ratio | `tests/unit/test_data_quality.py` PASS | RAR extraction (Paderborn) not enabled until approved tool verified |
| **Target / Split Leakage** | `stable_flag`/fault flags in features, overlapping windows, duplicate raw cycles across splits | `FORBIDDEN_LEAKAGE_KEYS` enforced in `SensorCycle`, `ChannelScaler`, `TabularPreprocessor`, API, AI4I; `SplitManifest` disjointness + guard gaps + SHA-256; shuffled-label control | `test_schemas.py`, `test_splits_and_features.py`, `test_stage4_5_7_8.py`, Stage VI matrix | `cooler_condition` has only 3 contiguous macro-runs in UCI 447 |
| **Adversarial API Payloads** | Oversized JSON, `NaN`/`Inf`, forbidden keys, mismatched mask lengths | Pydantic strict `extra="forbid"`, `max_body_bytes` (HTTP 413), finite check + sanitized HTTP 422 handler (no `Inf` echo 500s), rate limiter (HTTP 429) | `test_api_and_dashboard.py`, Stage VIII red-team matrix | In-memory rate limiter is single-process only; deploy behind reverse proxy for multi-worker |
| **Privilege Escalation / Unauth Access** | `viewer` calling `/v1/diagnose` or unauthenticated calls | `auth_mode="api_key_rbac"` with `hmac.compare_digest` and hierarchical `viewer < operator < admin` checks; `local_only` mode explicitly labeled | `test_api_and_dashboard.py` PASS | No OIDC/JWT/mTLS identity provider integrated yet |
| **Bundle / Audit Tampering** | Modified model weights, altered DB record or indexed column | `ModelBundle` + per-file SHA-256 verification on load/rollback; SQLite append-only logical hash chain checking digests **and** indexed columns | `test_stage4_5_7_8.py` PASS | Logical hash chain detects accidental tampering; does **not** cryptographically prove human authorization without PKI signatures |
| **Silent Auto-Promotion / Feedback Poisoning** | Operator feedback mutating frozen evidence or retraining unattended | `operator_feedback` table strictly isolated from `predictions`; duplicate & contradiction flags; `auto_retrain=False` in FSM | `test_stage4_5_7_8.py`, Stage VIII runner | No signed operator approval workflow yet |
| **Sensitive Payload Exposure** | Raw industrial telemetry leaking in logs or `/v1/metrics` | Structured request logs omit raw channel arrays; `/v1/metrics` returns `raw_payload_exposed: false` | `test_api_and_dashboard.py` PASS | External log retention policies depend on deployer |
