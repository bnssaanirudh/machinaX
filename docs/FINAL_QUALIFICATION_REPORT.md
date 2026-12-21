# MachinaSense-X Final Qualification Report (`v0.3.0-rc1` — F01–F25 / W01–W50)

**Baseline `origin/main` (Verified Remote CI):** `67fb4bf` — [Standard CI `50760641046`](https://github.com/bnssaanirudh/machinaX/actions/runs/50760641046) & [Live Services CI `50760641070`](https://github.com/bnssaanirudh/machinaX/actions/runs/50760641070) (both `completed / success`)  
**Previous Live Qualification:** `50759997117` on `555d070`  
**Local Qualification Run ID (F01–F25):** `qual_20261221_f01_f25` (historical `qual_20261221_v030` preserved intact)

## 1. Executive Verdict (Separate Qualification Layers)

| Layer | Verdict | Evidence |
|---|---|---|
| **Local MVP & Research Prototype** | **PASS** | UCI 447 3-seed matrix + CWRU 12 kHz + official NASA C-MAPSS (`13/13` SHA-256) + AI4I (separate) + **FULL PHM2012/PRONOSTIA (`C113 DONE`)** + **9/31 real-damage Paderborn (`C111 PARTIAL`)** |
| **Local Multi-Service Software** | **PASS (loopback/SQLite)** | Encrypted X.509 OPC-UA (`Basic256Sha256,SignAndEncrypt`), TCP MQTT (`paho-mqtt`), gateway reconciliation (`0` undocumented loss), **`900.406s` (15-min) + `60.0s` paced preflights** (`67,346` events, `0` dropped, `p95=7.003 ms`, `p99=73.12 ms`, RSS `-10.71 MB`, chain OK), live authenticated React→FastAPI `/v2` E2E |
| **Containerized Postgres/TimescaleDB & Mosquitto** | **PASS (remote CI)** | Verified on `67fb4bf` (`50760641070`) & `555d070` (`50759997117`): `timescale/timescaledb:2.17.2-pg16` migrations, tenant isolation, API v2, `pg_dump`/`pg_restore` round-trip (`C131`, `C132` **DONE**); `eclipse-mosquitto:2.0.20` auth TCP, anonymous reject & ACL publish-block (`C103` **DONE**) |
| **Full 5-Service Prod Compose & Kubernetes (`C138`)** | **PARTIAL** | Fixed real defect in `F02`/`F04` (`Dockerfile` missing `platform` extra + `migrations/`; `docker-compose.prod.yml` & `k8s/api-deployment.yaml` were booting v1 `entrypoint:app` instead of v2 `platform_api:create_platform_app_from_env`; added `/ready` DB probe). Live 5-service boot smoke added to `service-integration.yml` (local Docker daemon stopped, no `kind`/`k3d`/`minikube`; remote run deferred until push authorized) |
| **Dedicated 24-Hour Soak (`C108`)** | **PARTIAL** | Genuine **`900.406s` (15-min)** + `60.0s` preflights passed (`is_24h_soak=false`); 24h continuous run pending dedicated host |
| **Physical Target Hardware (`C87`/`C107`)** | **BLOCKED / PARTIAL** | Windows x86_64 host only (`host_or_emulation`); no ARM64 RPi, Jetson, Linux IPC, or plant PLC attached |
| **Authorized Cloud Staging (`C139`)** | **PARTIAL** | Dry-run budget/architecture plan (`docs/STAGING_DECISION_PLAN.md`) ready; external cloud NOT provisioned without owner approval |
| **Real Industrial Field Operations** | **NOT QUALIFIED** | Advisory-only (`actuation_enabled=false`); no field fleet, safety certification, or patentability claim |

## 2. Ticket Counts (Canonical `docs/task_register.json`)

- **`C01–C60`:** `60 DONE`
- **`C01–C100` (`G10` scope):** `96 DONE`, `3 PARTIAL` (`C82`, `C90`, `C100`), `1 BLOCKED` (`C87`)
- **`C101–C150`:** `38 DONE`, `12 PARTIAL`
- **`C01–C150` (total):** **`134 DONE`, `15 PARTIAL`, `1 BLOCKED`, `0 TODO`**
- **Gates `G1–G15`:** `G1–G8`, `G13` = **`PASS`** (`9/15`) · `G9–G12`, `G14–G15` = **`PARTIAL`** (`6/15`)

## 3. Historical vs F01–F25 Fixes
- **Historical (`W01–W50` / `67fb4bf`):** `G10`/`G13` reconciliation, `PostgresPlatformRepository` wiring & `to_timestamp` idempotency fix, safe `pg_dump`/`pg_restore` argv + `clean=False`, Mosquitto `0.0.0.0` container listener behind loopback port map, X.509 `opcua_adapter.py` security fixes, `tmp_path` test isolation, mobile `390px` CSS fix.
- **New in `F01–F05` (local, not yet pushed):**
  - `F01`: scrubbed stale `"pending Docker Desktop startup"` / `"live PG/Mosquitto containers"` text on `C82`, `C90`, `C100`, `C150`, `G9.json`, `G10.json`, `G10.md`, `README.md`, `CHANGELOG.md`, and this report.
  - `F02`/`F03`: added `ping()` on both repositories, `/ready` DB probe (`503` on outage), fail-closed `<32`-char `MACHINASENSE_JWT_SECRET` check in `production`, `seed_demo_tenant=False` default in `production`, `create_platform_app_from_env()` ASGI factory, `platform` extra + `migrations/` in `Dockerfile`, and switched `docker-compose.prod.yml` to v2 factory + `/ready` healthcheck.
  - `F04`: updated `infra/k8s/api-deployment.yaml` to v2 factory, `MACHINASENSE_ENV: "production"`, `MACHINASENSE_DATABASE_URL` secret ref, `/ready` readinessProbe, `allowPrivilegeEscalation: false`, and `capabilities.drop: ["ALL"]`.
  - `F05`: extended `.github/workflows/service-integration.yml` with bounded 5-service `docker compose -f infra/docker-compose.prod.yml up -d --build --wait` smoke + API restart persistence check (deferred pending push authorization).
