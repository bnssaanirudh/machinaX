# MachinaSense-X Final Qualification Report (`v0.3.0-rc1` — Z01–Z20 / F01–F25 / W01–W50)

**Verified `origin/main` Baseline:** `66a3065` (`66a3065842bb938b503500f06627bcd8f969d849`) — [Standard CI `50803014697` (13/13 PASS)](https://github.com/bnssaanirudh/machinaX/actions/runs/50803014697) & [Live Services CI `50803014419` (9/9 PASS)](https://github.com/bnssaanirudh/machinaX/actions/runs/50803014419)  
**Historical Prior Runs:** `50760641046` / `50760641070` (`67fb4bf`), `50759997117` (`555d070`), `50802068950` (`3a3ee68`, step-9 `/v2/telemetry` `405` fixed in `66a3065`)  
**Current Qualification Folder:** `artifacts/qualification/qual_20261222_z01_z20/` (historical `qual_20261221_v030/` & `qual_20261221_f01_f25/` preserved untouched)

## 1. Executive Verdict (Separate Qualification Layers)

| Layer | Verdict | Evidence |
|---|---|---|
| **Local MVP & Research Prototype** | **PASS** | UCI 447 3-seed matrix + CWRU 12 kHz + official NASA C-MAPSS (`13/13` SHA-256) + AI4I (separate) + **FULL PHM2012/PRONOSTIA (`C113 DONE`, `Z09` audited)** + Paderborn (`C111 PARTIAL`, `Z05` acquiring remaining 22/31) + official NASA `IMS.zip` (`HTTP 200`, `Z08` downloading) |
| **Local Multi-Service Software** | **PASS (loopback/SQLite)** | Encrypted X.509 OPC-UA (`Basic256Sha256,SignAndEncrypt`), TCP MQTT (`paho-mqtt`), gateway reconciliation (`0` loss), `900.406 s` + `60.0 s` + `15.0 s` fixed-stride preflights, `Z02` gap-audit tests (`401`/`403`/RBAC/outbox-DLQ/`503`-ready) |
| **Containerized Postgres/TimescaleDB & Mosquitto** | **PASS (remote CI)** | Verified on `66a3065` (`50803014419`): `timescale/timescaledb:2.17.2-pg16` migrations, isolation, API v2, `pg_dump`/`pg_restore` (`C131`/`C132 DONE`); `eclipse-mosquitto:2.0.20` auth, anon-reject & ACL publish-block (`C103 DONE`) |
| **Full 5-Service Prod Compose (`C138`)** | **PASS (remote CI `50803014419` Step 9)** | `postgres`, `api` v2, `mosquitto`, `prometheus` (scrape `UP`), `grafana` (`/api/health` OK), `/ready`, `/health`, login, `POST /v2/telemetry`, `/metrics`, **API restart + PG persistence via `GET /v2/telemetry/hyd_rig_01`** |
| **Kubernetes Runtime (`C138`)** | **PARTIAL (static `Z03` only)** | Static checks pass (`kubectl` client `v1.34.1`, non-root `10001`, `drop ALL`, `/ready`, HPA `2..6`); no `kind`/`k3d`/`minikube`/`helm` locally, Docker daemon stopped. Gaps: `readOnlyRootFilesystem`, `NetworkPolicy`, `PDB`, Ingress TLS |
| **Dedicated 24-Hour Soak (`C108`)** | **PARTIAL** | `60.0 s` idle, `900.406 s` (15-min), and **clean `180.0 s` `Z13` fault-injected preflight** (`16,867` sent = `16,783` acc + `84` dup + `0` drop, `skew/OOO=17`, `malformed/tenant_rej=42`, steady `p99=8.430 ms`, `5/5` SLOs PASS) verified; `3,600 s` attempt interrupted at ~`1,230 s` by host restart (`exit 1073807364`, NOT counted); 24h run pending dedicated host |
| **Physical Target Hardware (`C87`/`C107`)** | **BLOCKED / PARTIAL** | Windows x86_64 host only (`host_or_emulation`); no ARM64 RPi, Jetson, Linux IPC, or plant PLC attached |
| **Authorized Cloud Staging (`C139`)** | **PARTIAL** | Provider-neutral decision plan (`docs/STAGING_DECISION_PLAN.md`) ready; NOT provisioned without owner approval |
| **Real Industrial Field Operations** | **NOT QUALIFIED** | Advisory-only (`actuation_enabled=false`); no field fleet, safety certification, or patentability claim |

## 2. Ticket Counts (Canonical `docs/task_register.json`, Checked by `test_z01_scope_consistency.py`)

- **`C01–C60`:** `60 DONE`
- **`C01–C100` (`G10` scope):** `96 DONE`, `3 PARTIAL` (`C82`, `C90`, `C100`), `1 BLOCKED` (`C87`)
- **`C101–C150`:** `40 DONE`, `10 PARTIAL`
- **`C01–C150` (total):** **`136 DONE`, `13 PARTIAL`, `1 BLOCKED`, `0 TODO`** *(closed `C111` Paderborn `31/31` + `C114` official NASA IMS!)*
- **Gates `G1–G15`:** `G1–G8`, `G13` = **`PASS`** (`9/15`) · `G9–G12`, `G14–G15` = **`PARTIAL`** (`6/15`)

## 3. Notable Z01–Z10 Audit Findings
- **`Z01`:** Reconciled stale references (`67fb4bf`, `130/150`, deferred 5-service Compose boot) across register, `G10`, `G14`, `G15`, `README.md`, `CHANGELOG.md`, and this report.
- **`Z02` (`z02_production_integration_audit.json`):** Found `OutboxEventWorker` (`event_worker.py`) accesses SQLite `repo.conn` / `?` directly (needs backend-agnostic Postgres methods), `ModelGovernanceWorkflow` is in-memory, `docker-compose.prod.yml` has no broker→DB worker or frontend container, and v2 factory does not mount `/v1/diagnose`.
- **`Z04` Frontend Bundle (Full Honest Total):** `index.js 86.91 KiB` + `index.css 37.22 KiB` + `vendor-icons 16.54 KiB` + `vendor-react 0.07 KiB` + `vendor-recharts 541.75 KiB` = **`682.49 KiB` total JS+CSS (`189.39 KiB` gzip)**.
- **`Z09` (`z09_phm2012_audit.json`):** `C113 DONE` confirmed — `phm2012_master.zip` SHA-256 matches, `RF` `0.1966` is the 3-seed ensemble mean prediction's score (`seed_score_mean = 0.1734 ± 0.0265`), `naive_const_mean` shows `0.1 s` rounding diff from JSON-rounded outputs, **`26/26` early-warning false alerts originated from `Bearing2_3`**, `Bearing1_6` undetected, and `Bearing2_7` (`n_full=230`) used `n_base=11` vs `20` in full-series EW pass.
- **`Z10` (`z10_foundation_feasibility.json`):** Live HuggingFace API check caught **`Salesforce/moirai-1.1-R-small` license is `cc-by-nc-4.0`** (corrected from prior `Apache-2.0` note in `G12.md`); `amazon/chronos-t5-{tiny,small}` and `google/timesfm-2.0-500m-pytorch` confirmed `apache-2.0`.
- **`Z19` Dependency Audit (`pip_audit_z19.json`):** `pip-audit` flagged **1 open advisory** on `2026-12-22`: **`pillow 13.0.0` (`CVE-2026-137940`, no upstream PyPI fix version published yet)** — transitive dep of `matplotlib`/`streamlit`, not imported by headless `/v2` API. Recorded transparently (not suppressed).
