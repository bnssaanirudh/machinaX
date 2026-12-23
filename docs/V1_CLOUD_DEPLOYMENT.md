# MachinaSense-X v1.0 Cloud Deployment Readiness (`C194`)

> **Honest Status:** Production container configs and Kubernetes manifests are authored and statically validated, and the 5-service **Docker Compose** stack is remotely verified in GitHub Actions (`51316857242`). **NO live Kubernetes cluster (`C138`) or public cloud staging deployment (`C139`) is currently provisioned** — no paid infrastructure was created without owner authorization.

## 1. Deployment Tiers & Verification Status

| Tier | Config Location | Current Status |
|---|---|---|
| Local zero-setup demo (`SQLite WAL`) | `scripts/demo_start.{ps1,sh}` | **Verified locally** (1-command startup, ~3-min walkthrough) |
| 5-service Docker Compose (`TimescaleDB + API + Mosquitto + Prometheus + Grafana`) | `infra/docker-compose.prod.yml` | **Remotely verified** in GitHub Actions (`live-services` CI) |
| Kubernetes manifests (`Deployment`, `HPA`, non-root, probes) | `infra/k8s/api-deployment.yaml` | **Static validation only** (`kubectl` runtime cluster not provisioned) |
| Cloud staging with TLS Ingress (`C139`) | Reverse proxy / Caddy / cloud LB + DNS | **Not deployed** (awaiting explicit budget & hosting authorization) |

## 2. Required Production Environment Variables (Fail-Closed)
In `MACHINASENSE_ENV=production`, `create_platform_app_from_env()` **refuses to start** if either variable is missing or weak:
- `MACHINASENSE_ENV=production`
- `MACHINASENSE_DATABASE_URL=postgresql://user:pass@host:5432/machinasense` (refuses silent SQLite fallback)
- `MACHINASENSE_JWT_SECRET=<random >= 32 chars>` (generate via `python -c "import secrets; print(secrets.token_urlsafe(32))"`)
- `MACHINASENSE_CORS_ORIGINS=https://your-domain.example`
- `MACHINASENSE_SEED_DEMO=0` (leave disabled in real production; enable only on isolated demo staging with strong `MACHINASENSE_DEMO_PASSWORD`)

## 3. Probes, Storage & Minimum Resources
- **Liveness:** `GET /health` (`200 OK`, returns `version`, `backend_kind`, `models_loaded`, `actuation_enabled=false`)
- **Readiness:** `GET /ready` (`200 OK` when DB ping succeeds; `503 Service Unavailable` during DB outage)
- **Metrics:** `GET /metrics` (Prometheus exposition format)
- **Persistent volumes:** PostgreSQL/TimescaleDB data volume (`/var/lib/postgresql/data`), Mosquitto passwords/ACL config, Grafana dashboards
- **Recommended minimum demo sizing (low-cost single VM):** 2 vCPU, 4 GB RAM, 20 GB SSD (~$12–24/mo equivalent on standard VPS/container host; *not provisioned*). CPU PyTorch image needs no GPU.
- **TLS termination:** Terminate HTTPS at Caddy/Nginx/cloud load balancer forwarding `X-Forwarded-Proto` to the internal API container on port `8000`; restrict Postgres (`5432`) and Mosquitto (`1883`) to private container/VPC networks.

## 4. Deploy & Rollback Procedure
1. Pin immutable container digest and apply database migrations (`001_core.sql` → `006_v1_indexes.sql`, all additive & idempotent).
2. Take verified `pg_dump` backup (`PostgresPlatformRepository.pg_dump_command()`).
3. Roll out API container (`RollingUpdate`, `maxUnavailable: 0`), verify `/ready` returns `200` and `/v2/observability/summary` reports `db_healthy=true`.
4. **Rollback:** Redeploy previous image tag; because migrations `001`–`006` are strictly additive, rollback does not require destructive schema down-migrations. Restore from `pg_dump` only in case of data corruption.
