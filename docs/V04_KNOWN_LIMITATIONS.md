# MachinaSense-X v0.4 Known Limitations (Post-Prompt 01B & Phase XVII)

1. **Transitive Dependency Advisory (`pillow 13.0.0`):** `pip-audit` flags **`CVE-2026-137940` (`GHSA-rr9w-vmjp-9cg9`)** in `pillow 13.0.0` (`fix_versions=[]` on PyPI as of `2026-12-22`; `PIL.ImageMath` is never imported in `src/`, `app/`, or `scripts/`). CI runs with an explicit single-CVE exception and `::warning::` annotation (`review-by 2027-01-31`) so container & frontend builds still run.
2. **Confidence-Only Overconfidence Under OOD Shift (Real Negative Safety Finding, `G17`):** Under high `gaussian_noise (0.80)` and `bias_drift (0.50)` in `qual_20261222_p17/reliability_lab_report.json`, `cnn1d_uci447@1.1.0` coverage rose to `0.917` (`abst=0.083`, `valid=1.000`). Always pair selective confidence gating with the train-reference covariate drift monitor (`C164`, which flagged `+4σ` shift `max_z=5.3853 → SHIFT_DETECTED`).
3. **Live PostgreSQL `003`/`004` Extended Checks Pending Next Push:** `003_diagnostics.sql` migration + 5-service prod Compose boot already passed on `4bd5b01` ([`51116985765`](https://github.com/bnssaanirudh/machinaX/actions/runs/51116985765)). Newly expanded live PG assertions for `save_diagnostic()`, `alert_audit_log`, `OutboxEventWorker`, `pg_dump`/`pg_restore` of diagnostics, and `004_reliability_lab.sql` execute on the next authorized GitHub push (local Docker daemon stopped).
4. **OIDC External IdP:** `JWTAuthService` revocation is now DB-persistent (`revoked_tokens`, `C161`), and `ModelGovernanceWorkflow` persists to `governance_models`, but live external OIDC JWKS verification is not connected to an IdP tenant.
5. **Downsampled UI Telemetry Preview:** `replay-recorded` persists up to `30` evenly spaced points per primary channel (`PS1`, `TS1`, `VS1`, `FS1`, `EPS1`, `CE`) for responsive charting; full native-rate arrays feed `DiagnosticService`.
6. **Classical vs Neural Diagnostic Reality:** On clean UCI 447, classical `logistic_regression` (`0.8737`) still beats `cnn1d_uci447@1.1.0` (`0.7616`); on untouched Paderborn `31/31` real bearings, `LR` (`0.6243`) still fails on 3/8 unseen bearings (`K005`, `KA30`, `KI17`), and compound `KB23/24/27` hit `0.0%` `UNKNOWN`.
7. **External Hardware, Soak, Cloud & Dataset Blockers (`C01–C150`):**
   - `C87` (`BLOCKED`) / `C107` (`PARTIAL`): no physical ARM64 RPi, Jetson, or Linux IPC attached.
   - `C82` / `C104` (`PARTIAL`): no authorized plant PLC or mutual-TLS plant broker.
   - `C108` (`PARTIAL`): dedicated uninterrupted 24-hour (`86,400 s`) soak pending (`60s`, `900.4s`, `180s Z13` passed; `1h` attempt interrupted at `~1,230s` by host restart).
   - `C112` (`PARTIAL`): `XJTU-SY` requires manual download from interactive cloud folders (no SPDX license).
   - `C138` (`PARTIAL`) / `C139` (`PARTIAL`): live Kubernetes cluster and authorized cloud staging pending.
8. **Advisory & Legal Scope:** Not safety-certified, not field-fleet validated, no patentability/FTO assertion, and `actuation_enabled=false`.
