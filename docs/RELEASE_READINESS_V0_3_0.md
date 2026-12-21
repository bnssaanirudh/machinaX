# MachinaSense-X Release Readiness (`v0.3.0-rc1` — F01–F25 / W49)

**Decision:** **READY AS LOCAL `v0.3.0-rc1` RELEASE CANDIDATE (software, loopback/SQLite, lab-rig research, and remote-CI TimescaleDB/Mosquitto services).**  
**NOT approved as:** full 5-service prod Compose / Kubernetes live-verified, physical edge-qualified, live PLC-qualified, 24h-soak-qualified, cloud-staging-deployed, safety-certified, or industrial-fleet-validated production release. **No git tag created or pushed** without explicit owner authorization.

## Verified Remote CI Baseline (`origin/main` @ `67fb4bf`)
- Standard CI: [run `50760641046`](https://github.com/bnssaanirudh/machinaX/actions/runs/50760641046) — **`completed / success`**
- Live Services CI: [run `50760641070`](https://github.com/bnssaanirudh/machinaX/actions/runs/50760641070) — **`completed / success`** (real `timescale/timescaledb:2.17.2-pg16` + `pg_dump`/`pg_restore` + `eclipse-mosquitto:2.0.20` auth/ACL/anon-reject)
- Note: local `F01–F25` changes on `feat/machinasense-x-v1` (including the `F02`/`F04` v2 `platform_api` Compose/K8s/Dockerfile fixes and `F05` 5-service smoke workflow) have **not** yet been pushed to `origin/main` or executed on remote CI.

## Validated Clean-Host Commands
```powershell
# 1. Offline required CI parity
.venv/Scripts/python.exe scripts/run_local_ci.py

# 2. Frontend type-check & production build (code-split: 26.16 kB app chunk)
cd frontend && npm ci && npm run build

# 3. Real-cycle API smoke check (omit --local-asgi when Docker daemon is running)
.venv/Scripts/python.exe scripts/smoke_docker.py --local-asgi

# 4. Production v2 Compose deployment (inject real secrets via env / secret manager — NEVER commit!)
docker compose -f infra/docker-compose.prod.yml up -d --build --wait

# 5. Controlled rollback (Kubernetes)
kubectl rollout undo deployment/machinasense-api
```

## Safe Backup & Restore (PostgreSQL / TimescaleDB)
Uses `PostgresPlatformRepository.pg_dump_command()` / `pg_restore_command(..., clean=False)` returning `subprocess.run(..., shell=False)` argv lists resolved from `MACHINASENSE_DATABASE_URL` (verified live in CI `50760641070` / `50759997117` using `timescaledb_pre_restore()` / `timescaledb_post_restore()`).

## Residual Risks & External Blockers
- **`C138`:** Local Docker daemon stopped and no local `kind`/`k3d`/`minikube` cluster; live 5-service Compose smoke awaits push authorization or Docker Desktop startup.
- **`C117`:** `AdaptiveSensorReliabilityFusionV2` (`0.4908` clean / `0.2999` shifted) fixes its own context penalty vs `v2_no_context`, but trails `v1_no_context` (`0.3552` shifted), `fusion_quality_gated_v1.3` (`0.8021`), and classical `logistic_regression` (`0.8737`).
- **`C111–C114`/`C120`:** Full PHM2012/PRONOSTIA (`C113`) is **`DONE`**; Paderborn (`C111`) has 9/31 real-damage bearings benchmarked (`PARTIAL`); XJTU-SY (`C112`, cloud folders), IMS (`C114`, `HTTP 403/404`), and multi-GB foundation weights remain pending.
- **`C87`/`C107`/`C82`/`C104`:** Physical ARM64/Jetson/IPC hardware and plant PLC unavailable.
- **`C108`:** 24-hour continuous soak pending dedicated host (`900.406 s` 15-min & `60.0 s` preflights passed).
- **`C139`:** External cloud staging requires explicit owner provider/budget approval.
- Confidential IP dossiers stay strictly local and excluded from `public-main`.
