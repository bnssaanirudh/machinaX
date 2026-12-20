# MachinaSense-X Complete Repository Audit v2 (C101)

**Audit Date (UTC):** 2026-12-20T13:46:00Z  
**Starting Local Branch / Commit:** `feat/machinasense-x-v1` @ `d525f98` (clean working tree)  
**Starting Public Remote Branch / Commit:** `public-main` → `origin/main` (`https://github.com/bnssaanirudh/machinaX`) @ `8017b46`  
**Confidentiality Check:** `docs/IP_EVIDENCE_DOSSIER.md` is tracked locally on `feat/machinasense-x-v1` and strictly **excluded** from `public-main` / `origin/main`.

## 1. Verified Remote GitHub Actions CI History

| Run ID | Commit | Status | Conclusion | URL |
|---|---|---|---|---|
| `50608332181` | `800e1b2` | `completed` | `success` | https://github.com/bnssaanirudh/machinaX/actions/runs/50608332181 |
| `50617655918` | `43f93fc` | `completed` | `success` | https://github.com/bnssaanirudh/machinaX/actions/runs/50617655918 |
| `50618196762` | `8017b46` | `completed` | `success` | https://github.com/bnssaanirudh/machinaX/actions/runs/50618196762 |

## 2. Existing Task Register & Gate Baseline (C01–C100, Preserved Verbatim)

- **Task register (`docs/task_register.json`):** `100` tickets — **`94 DONE`**, **`4 PARTIAL`** (`C36`, `C42`, `C90`, `C100`), **`2 BLOCKED`** (`C82`, `C87`).
- **Gate SHAs (drift detected):**
  - `G1`: `PASS` (`git_sha=uncommitted` — historical Stage I emit)
  - `G2`, `G3`: `PASS` (`git_sha=ddd3ee6` — Stage I commit before Stages II–III emit)
  - `G4`, `G9`, `G10`: `PARTIAL` (`git_sha=54dbc97`)
  - `G5`, `G6`, `G7`, `G8`: `PASS` (`git_sha=54dbc97`)

## 3. Environment & Toolchain Snapshot

- **Host:** Windows 11 Build `26300`, 12 logical CPUs, 15.65 GiB RAM, no GPU, `43.3 GB` free disk on `C:/`
- **Python:** `.venv` CPython `3.12.13` (`torch 2.16.0+cpu`, `pytest 9.2.0`, `opentelemetry-api`, `cyclonedx-bom` present)
- **Node:** `v22.13.0`, `npm 8.19.4` (available for Phase XIII React/TypeScript/Vite frontend)
- **Docker:** CLI installed, **daemon stopped** after server restart (`dockerDesktopLinuxEngine` pipe absent)
- **`psql`:** Not installed locally (PostgreSQL backend will be verified via schema/SQL migration tests, SQLite parity, and Docker Compose config; live Postgres container test marked `PARTIAL` unless daemon is running)

## 4. Stale, Incomplete, or Qualification-Limited Findings Identified

1. **`README.md` scope drift:** Still reflects v0.1.0 research-only layout; lacks Phase XI–XV React frontend, platform v2 API, ONNX/edge agent, digital twin, and multi-tenant PostgreSQL architecture.
2. **`Dockerfile` dependency pinning:** Installs unpinned runtime specs instead of pinning directly to `requirements.lock` hashes/versions.
3. **Gitignored model weights (`best.pt`):** `artifacts/registry/bundles/cnn1d_uci447__1.1.0/` commits compact JSON metadata (`bundle.json`, `calibration.json`, `quality_bounds.json`, `scaler.json`), not the `.pt` binary — so fresh clones and CI cannot load real trained `cnn1d_uci447@1.1.0` weights without re-training or fetching release artifacts.
4. **C-MAPSS provenance (`C36`/`C42`):** Uses public GitHub mirror (`hankroark/Turbofan-Engine-Degradation`) because `data.nasa.gov` timed out initially and returned HTTP `403` on Round 4 re-probe. Re-checked in `C102`.
5. **MQTT/OPC-UA (`C82`):** Offline security contract only (`src/machinasense/replay/mqtt_adapter.py`); no live TCP MQTT broker test, no OPC-UA adapter (`asyncua`), no unified v2 telemetry envelope yet.
6. **Hardware qualification (`C87`):** Local Windows x86_64 CPU benchmark only; no ARM64/Jetson/PLC physical measurements or 24-hour soak test.
7. **Historical artifacts preserved:** All v0.1.0 runs (`stage1..stage8`, `matrix_uci447_3seed`, `v12_aug`, `v13_bal`, `stage4_ai4i`, `stage4_cmapss`, `stage7_cwru_transfer`, `cpu_edge_benchmark`, `sustained_stream_bench`) and `G1–G10` remain unmodified.
8. **Gate `G1–G3` provenance SHA:** Should remain documented as historical emissions (do not overwrite historical evidence).
