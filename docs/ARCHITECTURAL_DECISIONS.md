# Architectural Decision Records (ADRs) — MachinaSense-X

## ADR-001: Dual Storage (SQLite WAL + PostgreSQL/TimescaleDB) vs Distributed NoSQL
- **Decision:** Use SQLite WAL for standalone edge/offline demos and PostgreSQL + TimescaleDB for multi-tenant production behind one repository interface (`PlatformRepository` / `PostgresPlatformRepository`).
- **Alternatives rejected:** Cassandra/MongoDB/Kafka cluster — unwarranted operational complexity for single-rig / moderate-fleet advisory monitoring; lack ACID `telemetry_points` + `outbox_events` single-transaction writes.
- **Trade-off:** Two SQL dialects (`?` vs `%s`, `REAL` epoch vs `TIMESTAMPTZ`) require parity tests (`test_z02_prod_gap_audit.py` + live CI `50803014419`).

## ADR-002: Shared `DiagnosticService` Across v1 and v2 APIs
- **Decision:** Extract preprocessing, resampling, quality scoring, calibration, abstention, sealing, and occlusion into `DiagnosticService` (`src/machinasense/serving/diagnostic_service.py`) called by both `/v1/diagnose` and `/v2/diagnose`.
- **Alternatives rejected:** Duplicating inference code inside `platform_api.py` (drift risk) or running two separate containers always (breaks simple local startup).
- **Trade-off:** In-process PyTorch keeps local startup tiny while `api.py` shrank 107 lines; high-scale deployments can still split inference behind a queue later.

## ADR-003: Retain `ONNX FP32` Over Dynamic `INT8` Quantization
- **Decision:** Ship `onnx_fp32` (`178.7 KB`, `p50=0.369 ms`, `macro-F1=0.7616`, exact PyTorch parity `7.6e-6`).
- **Alternatives rejected:** Dynamic `INT8` (`64.3 KB`, `p50=2.900 ms` — **`7.9×` slower** on x86_64 CPU, `max_abs_diff=0.450`, `top1_agreement=false`).
- **Lesson:** Always benchmark quantized artifacts on the actual target CPU instead of assuming smaller = faster.

## ADR-004: `sessionStorage` JWT & Explicit Operating Modes (No Silent Fallback)
- **Decision:** Store JWT in `sessionStorage` (survives F5 refresh for operator workflow, clears on tab close) and render explicit `DISCONNECTED`/`ERROR` states rather than silently substituting fixture arrays.
- **Alternatives rejected:** `localStorage` (persists indefinitely across sessions, wider XSS blast radius); silent mock fallback (dangerous in safety-adjacent monitoring — masks outages as "healthy"!).
- **Trade-off:** Full production browser deployments should migrate to `HttpOnly; Secure; SameSite=Strict` cookies + CSRF token.

## ADR-005: Strictly Read-Only Protocols & Human-Gated Governance
- **Decision:** Hard-code `actuation_enabled=false`; raise `PermissionError` in `publish()`/`write_value()`/`call_method()`; reject `automated=true` model promotion and unreviewed CMMS export with HTTP `403`; enforce `CHECK(read_only=1)` / `CHECK(advisory_only=1)` in SQL.
- **Why:** Prevents accidental equipment actuation or silent unsafe model rollout in industrial environments.

## ADR-009..012 (v0.5)
- **ADR-009 Cross-Platform Bundle Byte Preservation (`A01`):** `.gitattributes` (`artifacts/registry/** -text`) preserves legacy `cnn1d_uci447@1.1.0` digest `7b318a7c0adb...` verbatim across Windows/Linux/Docker; future bundles use `write_canonical_json_lf()` (`newline="\n"`).
- **ADR-010 Post-Seal Immutability (`Prompt 01B`):** Move `per_channel` quality summaries inside `DiagnosticService.diagnose()` *before* calling `.sealed()` so `PredictionRecord.model_validate` passes identically on SQLite and PostgreSQL `JSONB` round-trips.
- **ADR-011 2nd-Cycle Confirmation Timestamping (`C173`):** Timestamp 2-consecutive-cycle warnings at `confirm_idx = i + 1` (eliminating 1-cycle lookahead) with Platt calibration on disjoint `cal_engines`.
- **ADR-012 2D SVG Topology Over 3D WebGL (`C176`):** Added interactive sensor-to-component topology in `+12 kB` JS instead of heavyweight Three.js dependencies.
