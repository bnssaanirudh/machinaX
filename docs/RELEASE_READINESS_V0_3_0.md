# MachinaSense-X Release Readiness (`v0.3.0-rc1` — W49)

**Decision:** **READY AS LOCAL `v0.3.0-rc1` RELEASE CANDIDATE (scoped to local software, loopback/SQLite services, and lab-rig research).**  
**NOT approved as:** physical edge-qualified, live PLC-qualified, cloud-staging-deployed, safety-certified, or industrial-fleet-validated production release. **No git tag created or pushed** without explicit owner authorization.

## Validated Commands (Clean Local Host)
```powershell
# 1. Offline required CI parity
.venv/Scripts/python.exe scripts/run_local_ci.py

# 2. Frontend type-check & production build (code-split: 26.16 kB app chunk)
cd frontend && npm ci && npm run build

# 3. Real-cycle API smoke check (use without --local-asgi when Docker Desktop is running)
.venv/Scripts/python.exe scripts/smoke_docker.py --local-asgi

# 4. Production deployment (inject real secrets via env / secret manager — NEVER commit!)
docker compose -f infra/docker-compose.prod.yml up -d --wait

# 5. Controlled rollback (Kubernetes)
kubectl rollout undo deployment/machinasense-api
```

## Safe Backup & Restore (PostgreSQL)
Uses `PostgresPlatformRepository.pg_dump_command()` / `pg_restore_command()` returning `subprocess.run(..., shell=False)` argv lists resolved from `MACHINASENSE_DATABASE_URL` (no literal `$VAR` strings). Test restore strictly into an isolated empty database before swapping.

## Residual Risks
- Docker Desktop stopped locally during qualification; live PG/Timescale/Mosquitto container boot queued in `.github/workflows/service-integration.yml` pending owner authorization to push.
- `C117` `AdaptiveSensorReliabilityFusionV2` (`0.4908` clean / `0.2999` shifted) fixes its own context penalty vs `v2_no_context`, but trails `v1_no_context` (`0.3552` shifted), `fusion_quality_gated_v1.3` (`0.8021`), and classical `logistic_regression` (`0.8737`).
- Full `Paderborn`/`XJTU-SY`/`IMS`/`PHM2012` corpora not downloaded (`C111–C114`).
- `C87` physical edge device unavailable (`BLOCKED`).
- Confidential IP dossiers stay strictly local and excluded from `public-main`.
