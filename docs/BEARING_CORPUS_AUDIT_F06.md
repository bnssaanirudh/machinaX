# Bearing Corpus Acquisition & Provenance Audit (F06 / C111–C114)

**Audit Timestamp:** `2026-12-21` · **Local Free Disk:** `41.66 GiB` (raw downloads kept strictly outside Git under `data/raw/`)

| Ticket | Corpus | Official Source Probed | HTTP Status | Size / Files | License / Terms | Acquisition Outcome |
|---|---|---|---|---|---|---|
| `C111` | **Paderborn Bearing Data Center** | [Zenodo `15845309`](https://zenodo.org/api/records/15845309) / [Uni Paderborn](https://groups.uni-paderborn.de/kat/BearingDataCenter/K001.rar) | `200 OK` | `31` `.rar` files, `5.189 GB` (official MD5s) | `CC BY 4.0` | **9/31 real-damage bearings downloaded, MD5-verified & extracted via `bsdtar 3.8.9`** (`720` `.mat` files, bearing-disjoint benchmark complete — **`PARTIAL`**; remaining `22/31` deferred) |
| `C112` | **XJTU-SY Bearing Datasets** | [WangBiaoXJTU/xjtu-sy-bearing-datasets](https://github.com/WangBiaoXJTU/xjtu-sy-bearing-datasets) | `200 OK` (README only) | `15` run-to-failure bearings | Cite Wang et al. 2020 (`IEEE TR`); no SPDX license | Interactive cloud links only (Google Drive, Dropbox, MediaFire, MEGA, Baidu) — no direct unauthenticated raw zip URL; stays **`PARTIAL`** |
| `C113` | **FEMTO-ST / PRONOSTIA (PHM2012)** | [wkzs111/phm-ieee-2012-data-challenge-dataset](https://github.com/wkzs111/phm-ieee-2012-data-challenge-dataset) | `200 OK` | `761.9 MB` zip (`42,744` extracted files; SHA-256 `9bef982d616f...`) | Unspecified by mirror; cite Nectoux et al. 2012 (original `femto-st.fr` retired) | **COMPLETE (`DONE`)** — ALL `6` `Learning_set` + ALL `11` `Test_set`/`Full_Test_Set` bearings evaluated (zero-leakage RUL + causal early warning, independently recomputed) |
| `C114` | **NASA IMS Bearings** | `phm-datasets.s3.amazonaws.com/NASA/4.+Bearings.zip` · `data.nasa.gov` · `catalog.data.gov` | `403 Forbidden` / `404 Not Found` | `~1.06 GB` (documented) | Public domain NASA (if accessible) | Genuine upstream access block (`403`/`404`, not bypassed); stays **`PARTIAL`** |

*Note: Existing verified `data/raw/` corpora remain intact: `uci_hydraulic_447`, `external_vibration_cwru` (12 kHz, 28 `.mat`), `nasa_cmapss` (official `13/13` SHA-256 `EXACT_BYTE_MATCH`), `uci_ai4i_601` (synthetic), and historical `femto_phm2012_sparse` (`55` CSVs).*
