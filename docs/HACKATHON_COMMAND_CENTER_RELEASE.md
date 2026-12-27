# MachinaSense-X Incident Command Center — Release Qualification (`v1.0.0-rc4`)

- **Branch:** `feat/hackathon-incident-command-center`
- **Base SHA:** `4390afde0c9031957d77585c3e288721bcc45a7a` (`feat/rc4-visual-polish`, double-green CI `51738068583`/`51738068231`; descends from `origin/main` @ `f217708`)
- **Release Label:** `v1.0.0-rc4` (preserved — not unqualified stable `v1.0.0`)

## 1. Verified New Capabilities
- **Additive DB Migration `010_demo_sessions.sql`:** Tenant-scoped `demo_sessions` & `demo_session_runs` across both SQLite WAL (`_migrate_sqlite()`) and PostgreSQL/TimescaleDB (`PostgresPlatformRepository`). Reset clears only demo session run links — never historical diagnostics or operator records.
- **`src/machinasense/serving/incident_command.py`:** Bounded 4-scenario catalog, paired same-input `forced_vs_selective` comparator (`computable: false` on all-missing/non-finite data), deterministic **evidence-grounded rule-based assistant** (8 intents, zero external LLM calls, injection-safe), HTML-escaped printable report with separate canonical `report_digest`, and immutable `ensemble_guarded.json` research loader.
- **`src/machinasense/serving/command_center_api.py`:** Authenticated `/v2/command-center/*` router (`401` unauth, `403` viewer mutate, `404` cross-tenant) mounted cleanly inside `create_platform_app()`.
- **`frontend/src/components/CommandCenterView.tsx`:** Guided **`00 Command Center`** tab & **`Run Incident Demo`** landing CTA preserving the exact Swiss editorial aesthetic and ALL 11 existing operational views untouched.

## 2. Verified Evidence Summary
- **Static & Bundle Checks:** Ruff clean · mypy clean (`101 source files`) · `register_tool.py validate` (`228` tickets untouched) · 3/3 zero-pickle bundles verified (`ensemble_uci447@1.0.0`, `xgb_uci447@1.0.0`, `cnn1d_uci447@1.1.0`).
- **Backend Automated Tests:** **`23/23 PASS`** (`test_incident_command.py`, `test_command_center_api.py`, `test_round6_hardening.py`, `test_c221_c224_v1rc4.py`, `test_durable_stream_hotfix.py`, `test_soak_evidence.py`, `test_qualification_consistency.py`).
- **Frontend Production Build:** `tsc --noEmit && vite build` clean (`9.27s`, zero new dependencies).
- **Playwright Chromium E2E:** Real landing CTA → login → `baseline_clean` → `all_sensors_missing` (`NOT COMPUTABLE`) → `Why UNKNOWN?` assistant → Research Explorer (`408 / 2205`) → JSON + HTML report download → reload persistence → existing views → mobile `390×844` (`0 px` overflow). Captures under `artifacts/hackathon_command_center/`.
- **Real Bugs Caught & Fixed During E2E:**
  1. `frontend/src/App.tsx`: added `'command'` to `allowed` tabs so **Run Incident Demo** navigates directly into `00 Command Center`.
  2. `command_center_api.py` + `CommandCenterView.tsx`: ensured fresh sessions with `0` runs include `selective_reason_codes: []` and `valid_fraction: 0.0` (prevented `.join()` crash).
- **Endurance (`MX-H07`):**
  - Historical immutable checkpoint: **`5 h 12 min 3 s`**, `313` cycles, `42,568` synthetic readings, `313/313` matched digests, `5` restarts (`artifacts/qualification/rc4_endurance_checkpoint_20261224.json`).
  - Concurrent isolated 24-hour soak launched into untracked `artifacts/local-soak-20261227/` on pinned baseline `4390afd` (live progress confirmed healthy; NOT claimed as 24h qualified).

## 3. Known Security, Scientific & Operational Boundaries
- `pip-audit`: unpatched transitive `pillow 13.0.0` (`CVE-2026-137940`, absent from prod Compose `Dockerfile.api`; present in legacy full `Dockerfile`/dev venv).
- Bandit: `0 HIGH / 1 MEDIUM` (`B608` in `stream_worker.py:58`, fixed internal SQL expression, parameter-bound values) `/ 14 LOW`.
- Disposable-cluster Trivy (`51527291133`): `53 HIGH / 0 CRITICAL` (no upstream fixes).
- Out-of-block 5% selective-risk target **unmet** on guarded full 3-model CV (`10.22%` 4-comp error at `36.83%` cov, `n=2,205`).
- No physical plant PLC, edge hardware qualification, public cloud staging, or completed 24-hour soak is claimed.
- **Safety:** `actuation_enabled=false`, `auto_work_order_created=false`, `causal_claim=false`.

## 4. Rollback Instructions
Switch back to verified `main` @ `f217708` (or `feat/rc4-visual-polish` @ `4390afd`). Migration `010_demo_sessions.sql` is strictly additive and does not modify existing tables or historical rows.
