# MachinaSense-X Final Qualification Report (`v0.3.0-rc1` — W01–W50)

**Qualification Run ID:** `qual_20261221_v030`  
**Local Branch / Baseline → Current:** `feat/machinasense-x-v1` (`5701959` → see latest commit)  
**Public Sanitized `origin/main`:** `8234031` (NOT pushed in this qualification run — awaits owner authorization per W01–W50 Rule 4)

## 1. Executive Verdict (Separate Qualification Layers)

| Layer | Verdict | Evidence |
|---|---|---|
| **Local MVP & Research Prototype** | **PASS** | UCI 447 3-seed matrix + CWRU + official NASA C-MAPSS (`13/13` SHA-256) + AI4I (separate) + sparse PHM2012 (`55` CSVs) |
| **Local Multi-Service Software** | **PASS (loopback/SQLite)** | Encrypted X.509 OPC-UA (`Basic256Sha256,SignAndEncrypt`), TCP MQTT (`paho-mqtt`), gateway reconciliation (zero undocumented loss), 60s paced soak (`5,863` events, `p99=4.621 ms`, `+7.2 MB` RSS, DB chain OK), live authenticated React→FastAPI `/v2` E2E |
| **Containerized Postgres/Timescale/Mosquitto** | **PARTIAL** | Real `psycopg` v3 `PostgresPlatformRepository`, fail-closed prod DSN, safe `pg_dump`/`pg_restore` argv, & GitHub Actions `service-integration.yml` authored; Docker Desktop stopped locally |
| **Dedicated 24-Hour Soak (`C108`/`W19`)** | **PARTIAL** | Genuine 60.0s preflight executed (`all_slos_passed=true`); 24-hour continuous run pending dedicated host |
| **Physical Target Hardware (`C87`/`W41`)** | **BLOCKED** | Windows x86_64 host only (`host_or_emulation`); no ARM64 RPi, Jetson, Linux IPC, or plant PLC attached |
| **Authorized Cloud Staging (`C139`/`W43`/`W44`)** | **PARTIAL** | Reproducible templates & dry-run ready; external cloud NOT provisioned without owner budget/approval |
| **Real Industrial Field Operations** | **NOT QUALIFIED** | Advisory-only (`actuation_enabled=false`); no field fleet, safety certification, or patentability claim |

## 2. Ticket Counts (Separated Strictly)
- **`C01–C60`:** `60 DONE`
- **`C01–C100` (`G10` scope):** `96 DONE`, `3 PARTIAL` (`C82`, `C90`, `C100`), `1 BLOCKED` (`C87`)
- **`C101–C150`:** `34 DONE`, `16 PARTIAL`
- **`C01–C150` (total):** `130 DONE`, `19 PARTIAL`, `1 BLOCKED`, `0 TODO`
- **Gates `G1–G15`:** `G1–G8`, `G13` = **`PASS`** (`9/15`) · `G9–G12`, `G14–G15` = **`PARTIAL`** (`6/15`)

## 3. Real Defects Caught & Fixed in W01–W50
1. **`G10.md`/`G10.json` mixed scope & stale NASA text (`W03`):** Fixed to strictly report `C01–C100` (`96/3/1`) and removed resolved NASA blocker note. Added `tests/unit/test_qualification_consistency.py`.
2. **`G13.json` stale chunk note (`W03`):** Updated to reflect Round 6 split (`index.js 26.16 kB`, `vendor-recharts 554.73 kB`).
3. **`platform_api.py` backend wiring (`W05`):** Wired `PostgresPlatformRepository.select_backend()`; `environment="production"` fails closed on missing `MACHINASENSE_DATABASE_URL`.
4. **`pg_dump`/`pg_restore` literal `$VAR` bug (`W11`):** Switched to safe env resolution returning `list[str]` argv (never literal `$MACHINASENSE_DATABASE_URL`).
5. **Two real `opcua_adapter.py` security bugs (`W16`):** (a) `set_security_string()` was called *after* `async with Client(...)` had opened an unencrypted session; moved before `async with client:`; (b) `asyncua` requires `"Basic256Sha256,SignAndEncrypt"` (comma), not underscore. Verified real encrypted X.509 session + untrusted server cert rejection!
6. **Mobile `390px` overflow (`W35`/`W36`):** Caught in real `mobile_alerts_390.png` screenshot; fixed `.layout` (`minmax(0, 1fr)`), `.card` (`overflow-x: auto`), and `.safety-banner` (`flex-wrap: wrap`).
7. **Live service CI workflow (`W14`):** Authored `.github/workflows/service-integration.yml` using pinned `timescale/timescaledb:2.17.2-pg16` and `eclipse-mosquitto:2.0.20` with zero `|| true` swallowing.

## 4. Key Newly Executed Qualification Evidence (`artifacts/qualification/qual_20261221_v030/`)
- **`W16` Encrypted X.509 OPC-UA & `W17` Gateway Reconciliation:** `gateway_reconciliation.json` (`8` sent = `5` accepted + `1` duplicate + `2` rejected, `0` undocumented loss; encrypted loopback PASS; wrong pinned cert rejected).
- **`W18` 60s Multi-Asset Preflight:** `soak/preflight_60s.json` (`60.0s` actual, `5,863` events, `97.72 ev/s`, p50 `1.547 ms`, p95 `3.204 ms`, p99 `4.621 ms`, RSS `39.67 → 46.87 MB`, `5,863/5,863` hash chain OK, `is_24h_soak=false`).
- **`W26` Leakage Audit & `W27/W32` C-MAPSS Naïve Baselines:** `experiment_reports/w26_w27_w32_report.json` (`uci_hydraulic_447` OK, `femto_phm2012_sparse` OK, negative control caught; `HGBR` beats all naïve baselines across `FD001–FD004` — e.g. `FD001 19.86 vs 39.85`, `FD003 20.90 vs 48.35`).
- **`W35/W37/W39` Live Authenticated Frontend, Auth Abuse & Load:** `service_integration/w39_auth_load.json` (`120` auth telemetry writes, Prometheus live), `screenshots/live_v2_authenticated.png`, `screenshots/mobile_alerts_390.png`; tampered/expired/wrong-issuer JWT, IDOR, & viewer→operator escalation all blocked.
- **`W40/W42` ONNX & Offline Edge Restart:** Deterministic finite all-missing logits on real `cnn1d_uci447_fp32.onnx`; WAL edge queue survives restart & retries flaky upload with zero duplicates.
- **`W28` Protocol vNext:** `docs/EXPERIMENT_PROTOCOL_VNEXT.md` explicitly classifies further UCI 447 runs as `EXPLORATORY` (not confirmatory).

## 5. Minimal Owner Action List to Reach Full Qualification
1. **Authorize push to GitHub** (`public-main` → `origin/main`, keeping both IP dossiers excluded) to execute the new `service-integration.yml` workflow against live `timescaledb:2.17.2-pg16` + `eclipse-mosquitto:2.0.20` containers!
2. **Start Docker Desktop** locally if you want local live Compose verification of `infra/docker-compose.prod.yml` and `infra/docker-compose.industrial.yml`.
3. **Provide target hardware / PLC** (if required) to close `C87` / `C104` / `C107` and a dedicated host for the 24-hour soak (`C108`).
4. **Approve staging provider/region/budget** (if required) before executing `C139` / `W44`.
5. **Decide on full multi-GB bearing corpora** (`Paderborn`, `XJTU-SY`, `IMS 1.06 GB`, full `PHM2012`) if confirmatory unseen-bearing-unit RUL benchmarks are needed (`C111–C114`/`C120`).
