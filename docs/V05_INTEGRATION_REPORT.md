# MachinaSense-X v0.5 Integration Report (Phase XVIII, `C171–C180` + Part A Repairs)

## 1. Six-Tier Qualification Reconciliation (`A03`)
| Layer | Status | Evidence |
|---|---|---|
| **Remotely Verified (`origin/main` `c0e7f46`)** | **PASS** | Standard CI `51311864619` (14/14) & Live Services CI `51311864620` (9/9: PG `001`–`004`, diagnostics digest, alert audit, outbox retry/DLQ, `pg_dump`/`pg_restore`, Mosquitto, 5-service prod Compose restart) |
| **Locally Implemented & Tested (`v0.5`)** | **PASS** | `A01` LF writer, `C171`–`C180`, migration `005_v05_platform.sql`, `demo_start.{ps1,sh}`, `19/19` Playwright E2E across 11 views, `G18` |
| **Laboratory Measured Research** | **PASS (separate corpora)** | UCI 447, Paderborn `31/31`, PHM2012 full, NASA IMS, CWRU 12 kHz, NASA C-MAPSS (`13/13` SHA-256, `C173` v2), AI4I (synthetic) |
| **Physically Validated Hardware / Plant** | **BLOCKED / PARTIAL** | `C87` (`BLOCKED`), `C107`/`C82`/`C104` (`PARTIAL`): no physical ARM64/Jetson/IPC or plant PLC |
| **Partially Implemented / Pending Host** | **PARTIAL** | `C108` (24h soak host), `C138` (live K8s cluster; 5-service Compose remotely verified), `C139` (cloud staging auth) |
| **Externally Blocked Data** | **PARTIAL** | `C112` (`XJTU-SY` manual interactive cloud download) |

## 2. Real Bugs Caught & Fixed During `A01–A03` & `C171–C180`
1. **Cross-platform CRLF/LF bundle checksum mismatch (`A01`):** `.gitattributes` (`artifacts/registry/** -text`) preserves historical `cnn1d_uci447@1.1.0` digest `7b318a7c0adb...` identically across Windows/Linux/Docker; `write_canonical_json_lf()` handles future bundles.
2. **Post-seal `record_digest` mutation (`pipeline.py`):** Moved `quality["per_channel"]` inside `DiagnosticService.diagnose()` *before* `.sealed()`, verified by `PredictionRecord.model_validate` on live PostgreSQL `JSONB` round-trips (`51311864620`).
3. **PostgreSQL `acquisition_type VARCHAR(32)` overflow (`003_diagnostics.sql`):** Widened to `VARCHAR(64)` (+ `ALTER TABLE` in `004`) to fit `synthetic_fixture_corrupted_all_missing` (`39` chars).
4. **Demo governance restart crash (`platform_api.py`):** Guarded `cnn1d_uci447@1.1.0` demo seeding against already-`ACTIVE` persisted records from `governance_models` (`test_c161_seeded_demo_restart_is_idempotent`).
5. **1-cycle confirmation lookahead (`early_warning.py`, `C173`):** Timestamped 2-consecutive-cycle warnings at `confirm_idx = i + 1` with disjoint `cal_engines` Platt calibration (`FD001` `eng_fa 0.15 → 0.00`).
6. **`.npz` repeated decompression (`run_v05_p0_experiments.py`):** Preloaded 17 channels once (`>3 min → 17 s`!), and matched train/test `<=240 pt` decimation parity (`LR` `0.3964 → 0.8399` clean!).
