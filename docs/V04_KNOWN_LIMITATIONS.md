# MachinaSense-X v0.4 Known Limitations

1. **In-Memory Governance & JWT Revocation:** `ModelGovernanceWorkflow` state and `JWTAuthService`'s `jti` revocation set live in-process; restarting a container or scaling horizontally across multiple replicas requires backing both with PostgreSQL/Redis.
2. **PostgreSQL Migration `003_diagnostics.sql` Not Yet Live-Tested:** `003_diagnostics.sql` and `PostgresPlatformRepository` diagnostic/audit methods are authored and verified against syntax + SQLite parity; live execution against `timescale/timescaledb:2.17.2-pg16` runs on the next authorized CI push (local Docker daemon is stopped).
3. **Downsampled UI Telemetry Preview:** `replay-recorded` stores up to `30` evenly spaced points per primary channel (`PS1`, `TS1`, `VS1`, `FS1`, `EPS1`, `CE`) for responsive charting; full 100 Hz native-rate arrays are fed to `DiagnosticService` for actual model inference.
4. **Classical vs Neural Diagnostic Reality:** On clean UCI 447, classical `logistic_regression` (`0.8737`) still beats active neural serving bundle `cnn1d_uci447@1.1.0` (`0.7616`); on untouched Paderborn `31/31` real bearings, `LR` (`0.6243`) still fails on 3/8 unseen bearings (`K005`, `KA30`, `KI17`), and compound `KB23/24/27` hit `0.0%` `UNKNOWN` abstention.
5. **External Hardware, Soak, Cloud & Dataset Blockers (`C01–C150`):**
   - `C87` (`BLOCKED`) / `C107` (`PARTIAL`): no physical ARM64 RPi, Jetson, or Linux IPC attached.
   - `C82` / `C104` (`PARTIAL`): no authorized plant PLC or mutual-TLS plant broker.
   - `C108` (`PARTIAL`): dedicated uninterrupted 24-hour (`86,400 s`) soak pending (`60s`, `900.4s`, `180s Z13` passed; `1h` attempt interrupted at `~1,230s` by host restart).
   - `C112` (`PARTIAL`): `XJTU-SY` requires manual download from interactive cloud folders (no SPDX license).
   - `C138` (`PARTIAL`) / `C139` (`PARTIAL`): live Kubernetes cluster and authorized cloud staging pending.
   - Transitive dependency advisory: `pip-audit` flagged `pillow 13.0.0` (`CVE-2026-137940`, no upstream PyPI fix published as of `2026-12-22`; not imported by headless `/v2` API).
6. **Advisory & Legal Scope:** Not safety-certified, not field-fleet validated, no patentability/FTO assertion, and `actuation_enabled=false`.
