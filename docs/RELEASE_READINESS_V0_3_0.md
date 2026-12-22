# MachinaSense-X Release Readiness (`v0.3.0-rc1` — Z01–Z20 / F01–F25 / W49)

**Decision:** **READY AS LOCAL `v0.3.0-rc1` RELEASE CANDIDATE (software, loopback/SQLite, lab-rig research, remote-CI TimescaleDB/Mosquitto, AND remote-CI 5-service prod Compose boot).**  
**NOT approved as:** Kubernetes live-verified, physical edge-qualified, live PLC-qualified, 24h-soak-qualified, cloud-staging-deployed, safety-certified, or industrial-fleet-validated production release. **No git tag created or pushed** without explicit owner authorization.

## Verified Remote CI Baseline (`origin/main` @ `66a3065`)
- Standard CI: [run `50803014697`](https://github.com/bnssaanirudh/machinaX/actions/runs/50803014697) — **`completed / success` (13/13 steps)**
- Live Services CI: [run `50803014419`](https://github.com/bnssaanirudh/machinaX/actions/runs/50803014419) — **`completed / success` (9/9 steps)** — includes `timescale/timescaledb:2.17.2-pg16`, `pg_dump`/`pg_restore`, `eclipse-mosquitto:2.0.20` auth/ACL/anon-reject, **AND full 5-service prod Compose boot (`postgres`, `api` v2, `mosquitto`, `prometheus` UP, `grafana` OK, API restart + PG persistence)**.

## Validated Clean-Host Commands
```powershell
# 1. Offline required CI parity
.venv/Scripts/python.exe scripts/run_local_ci.py

# 2. Frontend type-check & production build (total JS+CSS: 682.49 KiB, 189.39 KiB gzip)
cd frontend && npm ci && npm run build

# 3. Real-cycle API smoke check (omit --local-asgi when Docker daemon is running)
.venv/Scripts/python.exe scripts/smoke_docker.py --local-asgi

# 4. Production v2 Compose deployment (inject real secrets via env / secret manager — NEVER commit!)
docker compose -f infra/docker-compose.prod.yml up -d --build --wait

# 5. Controlled rollback (Kubernetes)
kubectl rollout undo deployment/machinasense-api
```

## Safe Backup & Restore (PostgreSQL / TimescaleDB)
Uses `PostgresPlatformRepository.pg_dump_command()` / `pg_restore_command(..., clean=False)` returning `subprocess.run(..., shell=False)` argv lists resolved from `MACHINASENSE_DATABASE_URL` (verified live in CI `50803014419` / `50760641070` using `timescaledb_pre_restore()` / `timescaledb_post_restore()`).

## Residual Risks & External Blockers
- **`C138`:** 5-service Compose boot verified in CI `50803014419`; **Kubernetes live runtime** pending cluster (`Z03` static audit only) and `Z02` gaps (`OutboxEventWorker` SQLite-only, in-memory governance, no broker→DB Compose worker, no frontend container in prod Compose).
- **`C117`:** `AdaptiveSensorReliabilityFusionV2` (`0.4908` clean / `0.2999` shifted) trails `v1_no_context` (`0.3552` shifted), `fusion_quality_gated_v1.3` (`0.8021`), and classical `logistic_regression` (`0.8737`).
- **`C111–C114`/`C120`:** Full PHM2012/PRONOSTIA (`C113`, `Z09` audited), **ALL `31/31` Paderborn Zenodo `15845309` (`C111`, `Z06`/`Z11`/`Z12` verified)**, and **official NASA `IMS.zip` (`C114`, `Z08`/`Z12` verified)** are all **`DONE`**! `XJTU-SY` (`C112`, interactive cloud folders) and foundation weights (`Z10`; note `moirai-1.1-R-small` is `cc-by-nc-4.0`) remain pending.
- **`C87`/`C107`/`C82`/`C104`:** Physical ARM64/Jetson/IPC hardware and plant PLC unavailable.
- **`C108`:** 24-hour continuous soak pending dedicated host (`900.406 s`, `60.0 s`, and `15.0 s` fixed-stride preflights passed).
- **`C139`:** External cloud staging requires explicit owner provider/budget approval.
- Confidential IP dossiers stay strictly local and excluded from `public-main`.
