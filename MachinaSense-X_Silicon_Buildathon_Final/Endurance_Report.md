# Endurance Validation Report — MachinaSense-X (`v1.0.0-rc4`)

**Qualification Status:** `PARTIAL_VERIFIED` (`full_24h_qualified: false`)  
**Policy:** Individual runs are reported **separately** and are **never concatenated** to represent a continuous 24-hour run. All runs execute real `ensemble_uci447@1.0.0` inference on synthetic telemetry over local SQLite `TestClient` (not plant telemetry, PostgreSQL endurance, or physical hardware).

## Verified Runs Comparison

| Run | Status | Elapsed Time | Cycles | Readings (HB / DB) | Digests Matched | Restarts | DB Integrity | Gaps >180s | p50 / p95 Latency | Median / Peak RSS |
|---|---|---:|---:|---:|---:|---:|---|---:|---:|---:|
| **24 Dec 2026 Checkpoint** *(immutable)* | `VERIFIED_PARTIAL_CHECKPOINT` | **`5 h 12 min 3 s`** (`18,723 s`) | `313` | `42,568` | **`313 / 313`** | `5` | `ok` | `0` (max `74.4 s`) | `297 / 672 ms` | `106.03 / 337.61 MB` |
| **27 Dec 2026 24h Attempt** | `INTERRUPTED_BY_OWNER_SWITCH_TO_2H` | `45 min 6 s` (`2,705.7 s`) | `46` | `6,256 / 6,336` | **`46 / 46`** | `0` | `ok` | `0` (max `69.1 s`) | `312 / 1,547 ms` | `103.55 / 333.00 MB` |
| **27 Dec 2026 2h Attempt** | `INTERRUPTED_BY_HOST_RESTART` | `1 h 0 min 2 s` (`3,601.7 s`) | `61` | `8,296 / 8,376` | **`61 / 61`** | `0` | `ok` | `0` (max `60.8 s`) | `297 / 671 ms` | `103.89 / 334.90 MB` |

*(DB row counts on Dec 27 include 80 pre-seeded demo telemetry rows. Heartbeat-prefix SHA-256 for the immutable 24 Dec checkpoint: `0b62d27fb8904e4b0f6903fe1d39a44490cbecea9d8df464712fde9ac6896387`.)*

## What This Proves vs Does Not Prove
- **Proves:** Stable median memory (~`104–106 MB`, flat across hours — no runaway leak), sub-`320 ms` median end-to-end diagnostic cycle latency, `100%` SHA-256 prediction digest consistency across `420` independently verified cycles (`313 + 46 + 61`), and clean SQLite integrity (`ok`).
- **Does NOT prove:** Continuous 24-hour uptime, live PostgreSQL/TimescaleDB endurance, network throughput under plant jitter, or industrial safety certification.

Raw SQLite databases remain private/untracked; sanitized aggregate evidence is stored in `artifacts/qualification/rc4_endurance_checkpoint_20261224.json` and `artifacts/qualification/endurance_audit_20261228.json`.
