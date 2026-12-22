# Staging Decision, Capacity & Budget Plan (F22 / C139)

> **Authorization Gate:** **NO external cloud resources have been provisioned** and **NO paid compute credits have been spent**. This document is a provider-neutral decision package for owner sign-off prior to running `C139` / `F23`.

## 1. Minimum Staging Topology (Single-Region, Ephemeral / Demo Only)
- **Compute:** 1× VM (`2–4 vCPU`, `8 GiB RAM`, `40 GiB SSD`, Linux x86_64) running `infra/docker-compose.prod.yml` (`timescale/timescaledb:2.17.2-pg16`, `api` v2 `0.3.0-rc1`, `mosquitto:2.0.20`, `prometheus:v2.55.1`, `grafana:11.3.0`).
- **Reverse Proxy / TLS:** Caddy or nginx with automated ACME TLS 1.3 terminating strictly `:443`; keep Postgres `:5432`, Mosquitto `:1883`, Prometheus `:9090`, and Grafana `:3000` bound to private/loopback network only.
- **Data Policy:** Demo/synthetic telemetry & verified public lab-rig models (`cnn1d_uci447@1.1.0`) **only**. **NEVER** upload proprietary plant data, customer credentials, or confidential IP dossiers.

## 2. Indicative Monthly Cost Envelope (Verify Current Provider Rates Before Approval)
| Tier | Example Compute Profile | Estimated Range (USD/mo) | Intended Use |
|---|---|---:|---|
| **Ephemeral QA (72h)** | 1× `2 vCPU / 8 GiB` + 40 GiB SSD (torn down after `F23`) | ~\$5–\$15 | Bounded staging smoke + TLS + backup/restore |
| **Always-On Staging** | 1× `2–4 vCPU / 8 GiB` + 60 GiB SSD + daily snapshot | ~\$40–\$95 | Demo dashboard & multi-tenant QA |
| **Managed HA (Deferred)** | Managed Postgres/Timescale + K8s (`2..6` replicas HPA) | ~\$220–\$550+ | Future authorized pilot only (out of scope for RC) |

*Prices are indicative order-of-magnitude estimates only; verify live pricing and apply a hard billing alert / spending cap in the chosen cloud account before provisioning.*

## 3. Secrets, Network Isolation & Rollback
- **Required secrets (inject via secret manager / runtime env — never commit):** `POSTGRES_USER`, `POSTGRES_PASSWORD`, `MACHINASENSE_JWT_SECRET` (`>=32` random bytes), `GRAFANA_ADMIN_PASSWORD`, `MOSQUITTO_PASSWORDS_FILE`.
- **Fail-closed defaults:** `MACHINASENSE_ENV=production` refuses missing DSN, refuses `<32`-char JWT secret, and sets `MACHINASENSE_SEED_DEMO=0`.
- **Backup/Restore:** `PostgresPlatformRepository.pg_dump_command()` + `pg_restore_command(..., clean=False)` wrapped in `timescaledb_pre_restore()` / `timescaledb_post_restore()` (verified live in CI `50803014419` / `50760641070`).
- **Rollback & Teardown:** `docker compose -f infra/docker-compose.prod.yml down -v` (or `kubectl rollout undo deployment/machinasense-api` on Kubernetes) + delete ephemeral VM/volume/DNS records.

## 4. Explicit Owner Approval Checklist (Required Before `F23`)
- [ ] Cloud provider, account ID, and region selected
- [ ] Hard monthly spending ceiling and billing alert approved
- [ ] Authorized DNS domain / TLS certificate method approved
- [ ] Secret manager / credential delivery channel approved
- [ ] Confirmed demo-only dataset scope (no real plant data, no public anonymous access)
