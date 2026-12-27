# MachinaSense-X Incident Command Center — Architecture & Execution Plan

**Base SHA:** `4390afde0c9031957d77585c3e288721bcc45a7a` (`feat/rc4-visual-polish`, descends from verified `origin/main` @ `f21770875321298cca36d5225974e12aa4b9dfab`)  
**Feature Branch:** `feat/hackathon-incident-command-center`  
**Release Designation:** `v1.0.0-rc4` (preserved — not unqualified `v1.0.0`)

## 1. Existing Contracts Reused (Zero Parallel Mocks)
- **Diagnostic Core:** `DiagnosticService` (`artifacts/registry/bundles/`: `ensemble_uci447@1.0.0` active, `xgb_uci447@1.0.0`, `cnn1d_uci447@1.1.0`) and `TelemetryInferencePipeline.diagnose_and_persist()`.
- **Scenario Perturbations:** `machinasense.serving.pipeline.load_recorded_hydraulic_cycle()` and `machinasense.reliability.fault_lab.apply_fault_injection()`.
- **Storage & Auth:** `PlatformRepository` (SQLite WAL) and `PostgresPlatformRepository` (PostgreSQL/TimescaleDB), `JWTAuthService`, `ROLE_RANK`, strict tenant scoping.
- **Immutable Evaluation Artifacts:** `artifacts/qualification/ensemble_guarded.json` (`n=2,205`, 4 discrete policies) and `artifacts/qualification/qual_20261224_v1rc4/c223_component_selective_eval.json`.
- **Existing Frontend:** Landing Page + all 11 console views preserved verbatim, extended with **`00 Command Center`** and **`Run Incident Demo`** entry using existing Swiss editorial tokens (`#F1EEE7`, `#111`, `#FF9100`).

## 2. Additive Extensions
- **Migration `010_demo_sessions.sql`:** Adds tenant-scoped `demo_sessions` and `demo_session_runs` (mirrored in SQLite `_migrate_sqlite()`). Never mutates historical diagnostics or real operator records on demo reset.
- **`src/machinasense/serving/incident_command.py`:** Scenario catalog, paired same-input `forced_vs_selective` comparator (`computable: false` on all-missing/non-finite data), deterministic **evidence-grounded rule-based assistant** (zero external LLM/network calls, prompt-injection safe), HTML-escaped printable report renderer with separate canonical `report_digest`, and validated research-artifact loader.
- **`src/machinasense/serving/command_center_api.py`:** Thin `/v2/command-center/*` FastAPI router with auth/RBAC/tenant isolation (`401` unauth, `403` viewer mutate, `404` cross-tenant), mounted in `create_platform_app()`.
- **`frontend/src/components/CommandCenterView.tsx`:** Guided 5-step Incident Command Center (`Baseline → Fault Injected → Diagnose & Compare → Review Evidence → Human Advisory / Export`), Forced-vs-Selective comparison, evidence-linked timeline, printable HTML + JSON export, rule-based assistant, and artifact-backed Risk/Coverage Explorer.

## 3. Non-Negotiable Boundaries
- `actuation_enabled=false`, `auto_work_order_created=false`, `causal_claim=false`.
- Direct UI replay remains explicitly distinguished from durable lease-fenced stream processing (`stream_worker.py`).
- Existing 228-ticket task register remains untouched; hackathon work packages are tracked in [HACKATHON_COMMAND_CENTER_PROGRESS.md](HACKATHON_COMMAND_CENTER_PROGRESS.md).
- Isolated `MX-H07` 24-hour synthetic soak launched concurrently into untracked `artifacts/local-soak-20261227/` against pinned baseline `4390afd`.
