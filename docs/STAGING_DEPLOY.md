# Staging Deployment Guide & Runbook (C139)

> **Authorization Notice:** No external cloud infrastructure has been provisioned and no paid compute credits were spent. This runbook defines the reproducible staging deployment once the project owner approves a cloud account and monthly budget.

## 1. Prerequisites
- Target Linux host or managed Kubernetes cluster (e.g., 2–4 vCPU, 8 GiB RAM).
- TLS termination certificate (Let's Encrypt / managed Ingress / ACM).
- Secret manager entries (never commit values): `POSTGRES_USER`, `POSTGRES_PASSWORD`, `MACHINASENSE_JWT_SECRET` (`>=32` random bytes), `GRAFANA_ADMIN_PASSWORD`, optional `MACHINASENSE_OIDC_ISSUER`.

## 2. Docker Compose Production Profile (`infra/docker-compose.prod.yml`)
```bash
export POSTGRES_USER=machina
export POSTGRES_PASSWORD="<from-secret-manager>"
export MACHINASENSE_JWT_SECRET="<from-secret-manager>"
export GRAFANA_ADMIN_PASSWORD="<from-secret-manager>"
docker compose -f infra/docker-compose.prod.yml up -d --wait
```
Includes:
- `timescale/timescaledb:latest-pg16` with automatic init of `migrations/postgres/001_core.sql` & `002_timeseries.sql`
- `api` (non-root `uid=10001`, JWT + RBAC enforced)
- `mosquitto` (read-only ACL, `allow_anonymous false`)
- `prometheus` (`:9090`, scrapes `/metrics`) + `grafana` (`:3000`, preloaded dashboard JSON)

## 3. Kubernetes Rollout (`infra/k8s/api-deployment.yaml`)
```bash
kubectl apply -f infra/k8s/api-deployment.yaml
kubectl rollout status deployment/machinasense-api
# Controlled rollback:
kubectl rollout undo deployment/machinasense-api
```
Includes `runAsNonRoot`, `maxUnavailable: 0`, readiness/liveness probes (`/health`), CPU/RAM requests & limits, and HPA (`2..6` replicas @ 70% CPU).
