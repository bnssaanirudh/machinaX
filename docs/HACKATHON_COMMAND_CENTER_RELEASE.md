# MachinaSense-X Incident Command Center — Release Qualification (`v1.0.0-rc4`)

- **Branch:** `feat/final-submission-freeze-rc4` (extends `feat/hackathon-incident-command-center` @ `68f4e5a`)
- **Base SHA:** `68f4e5adc3d8a4b5c14f189eb518be03e236a9fe` (`main`, double-green CI `52110792476`/`52110792569`; prior visual polish `4390afd`)
- **Release Label:** `v1.0.0-rc4` (preserved — not unqualified stable `v1.0.0`)

## 1. Verified New Capabilities
- **Additive DB Migration `010_demo_sessions.sql`:** Tenant-scoped `demo_sessions` & `demo_session_runs` across both SQLite WAL (`_migrate_sqlite()`) and PostgreSQL/TimescaleDB (`PostgresPlatformRepository`). Reset clears only demo session run links — never historical diagnostics or operator records.
- **`src/machinasense/serving/incident_command.py`:** Bounded 4-scenario catalog, paired same-input `forced_vs_selective` comparator (`computable: false` on all-missing/non-finite data), deterministic **evidence-grounded rule-based assistant** (8 intents, zero external LLM calls, injection-safe), HTML-escaped printable report with separate canonical `report_digest`, and immutable `ensemble_guarded.json` research loader.
- **`src/machinasense/serving/command_center_api.py`:** Authenticated `/v2/command-center/*` router (`401` unauth, `403` viewer mutate, `404` cross-tenant) mounted cleanly inside `create_platform_app()`.
- **`frontend/src/components/CommandCenterView.tsx`:** Guided **`00 Command Center`** tab & **`Run Incident Demo`** landing CTA preserving the exact Swiss editorial aesthetic and ALL 11 existing operational views untouched.

## 2. Verified Evidence Summary
- **Static & Bundle Checks:** Ruff clean · mypy clean (`101 source files`) · `register_tool.py validate` (`228` tickets untouched) · 3/3 zero-pickle bundles verified (`ensemble_uci447@1.0.0`, `xgb_uci447@1.0.0`, `cnn1d_uci447@1.1.0`).
- **Backend Automated Tests:** **`112/112 PASS`** offline (`109` passed in full concurrent run + `3` two-process replica tests `test_c205`, `test_c212`, `test_c221` passed `3 passed in 46.57s` isolated after concurrent cold-start timeouts).
- **Frontend Production Build:** `tsc --noEmit && vite build` clean (zero new dependencies).
- **Playwright Chromium E2E:** **`19/19 PASS`** (final recorded browser evidence; earlier release checkpoint had 14 checks) — Landing CTA → `#console/command` → login → `baseline_clean` (inline `Forced Argmax` bars) → `all_sensors_missing` (`NOT COMPUTABLE`) → `Why UNKNOWN?` assistant → Research Explorer (`408 / 2205`, 4-dot discrete Recharts `ScatterChart`) → JSON + HTML report download (advances step `5 · Advisory / Export`) → `#console/command` reload persistence → existing views → mobile `390×844` (`0 px` overflow). Captures under `artifacts/hackathon_command_center/` and `MachinaSense-X_Silicon_Buildathon_Final/`.
- **Real Bugs Caught & Fixed During E2E:**
  1. `frontend/src/App.tsx`: added `'command'` to `allowed` tabs + URL hash (`#console/<tab>`) & `sessionStorage` reload persistence.
  2. `command_center_api.py` + `CommandCenterView.tsx`: ensured fresh sessions with `0` runs include `selective_reason_codes: []` and `valid_fraction: 0.0` (prevented `.join()` crash).
- **Endurance (`MX-H07`, `artifacts/qualification/endurance_audit_20261228.json`, `full_24h_qualified=false`):**
  - Historical immutable Dec 24 checkpoint: **`5 h 12 min 3 s`**, `313` cycles, `42,568` synthetic readings, **`313/313`** matched digests, `5` restarts, SQLite `ok`.
  - Dec 27 24h attempt (interrupted — owner switched to 2h): `45m 6s`, `46` cycles, **`46/46`** digests, SQLite `ok`.
  - Dec 27 2h attempt (interrupted — host restart): `1h 0m 2s`, `61` cycles, **`61/61`** digests, SQLite `ok`.
  - Individual runs are NEVER concatenated to claim continuous 24-hour qualification.

## 3. Known Security, Scientific & Operational Boundaries
- `pip-audit`: unpatched transitive `pillow 13.0.0` (`CVE-2026-137940`, absent from prod Compose `Dockerfile.api`; present in legacy full `Dockerfile`/dev venv).
- Bandit: `0 HIGH / 1 MEDIUM` (`B608` in `stream_worker.py:58`, fixed internal SQL expression, parameter-bound values) `/ 14 LOW`.
- Disposable-cluster Trivy (`51527291133`): `53 HIGH / 0 CRITICAL` (no upstream fixes).
- Out-of-block 5% selective-risk target **unmet** on guarded full 3-model CV (`10.22%` 4-comp error at `36.83%` cov, `n=2,205`).
- No physical plant PLC, edge hardware qualification, public cloud staging, or completed 24-hour soak is claimed.
- Scenario mutation is demo-only: seeded local SQLite `demo_org/hyd_rig_01` only; production, PostgreSQL, other tenants and non-fixture assets are denied. This restriction is proposed in the final-checks change and needs its own CI result before merge.
- **Safety:** `actuation_enabled=false`, `auto_work_order_created=false`, `causal_claim=false`.

## 4. Rollback Instructions
Switch back to verified `main` @ `f217708` (or `feat/rc4-visual-polish` @ `4390afd`). Migration `010_demo_sessions.sql` is strictly additive and does not modify existing tables or historical rows.
