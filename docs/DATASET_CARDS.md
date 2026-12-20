# MachinaSense-X Dataset Cards (v0.2.0)

> Strict rule: **NEVER pool metrics across datasets.** Acquisition type, grouping, license, and provenance are recorded separately per corpus.

| Dataset | Acquisition Type | Source & Provenance | License / Terms | Split Strategy & Key Caveats |
|---|---|---|---|---|
| **UCI Hydraulic Systems (447)** | `real_lab_rig` | UCI ML Repository (`2,205` × 60s cycles, 17 multi-rate channels: 100/10/1 Hz) | CC BY 4.0 (check landing page) | Blocked guard-gap (`block=20, gap=2`, hash `f87d7eb20655...`). Max lag-1 `r=0.999934`; `cooler_condition` has only 3 macro-runs. Contemporaneous cycle-end diagnosis, NOT early warning. |
| **CWRU 12 kHz Bearing** | `real_lab_rig` | Case Western Reserve Univ. (`28` `.mat` files, `2,240` windows) | Public research corpus (cite CWRU) | Tested under load-disjoint (`0→3 HP`) and unseen fault-diameter (`0.007"→0.014"`). **Load-disjoint ≠ unseen bearing unit.** |
| **UCI AI4I 2020 (601)** | `synthetic_fixture` / synthetic tabular | UCI ML Repository (`10,000` rows, 6 process features) | CC BY 4.0 | Strictly excludes `UDI`, `Product ID`, `Machine failure`, `TWF/HDF/PWF/OSF/RNF`. No fake temporal sequences. |
| **NASA C-MAPSS (`FD001–FD004`)** | `simulated_trajectory` | Official `https://data.nasa.gov/docs/legacy/CMAPSSData.zip` (`12,425,978 B`, SHA-256 `74bef434...`); **`13/13` local files `EXACT_BYTE_MATCH`** | NASA public research dataset | Engine-level splits only (windows never cross engines). Simulated turbofan degradation — NOT field validation. |
| **FEMTO-ST / PRONOSTIA (PHM 2012)** | `real_lab_rig` (sparse mirror) | GitHub mirror (`Bearing1_1`, `Bearing1_2`, `Bearing2_1`; `20` CSVs/bearing) | Original challenge public research (cite IEEE PHM 2012) | Sparse subsample from first 1,000 files per bearing (`C113`). Full archive needed for official challenge RUL scoring. |
| **Paderborn Bearing (UPB)** | `real_lab_rig` (adapter only) | Zenodo record `15845309` (`HTTP 200`, `162–174 MB`/RAR) | **CC BY 4.0** | Bearing-disjoint adapter & manifest template implemented (`C111`); full multi-RAR download deferred after prior Zenodo drop. |
| **XJTU-SY Bearing** | `real_lab_rig` (adapter only) | Official repo `WangBiaoXJTU/xjtu-sy-bearing-datasets` (`HTTP 200` README) | Public academic (cite Wang et al.) | Causal CSV parser & bearing-disjoint splitter implemented (`C112`); external multi-GB download not fetched. |
| **IMS Bearing (NASA/UC)** | `real_lab_rig` (adapter only) | `https://data.nasa.gov/docs/legacy/IMS.zip` (`HTTP 200`, `1.06 GB`) | NASA public research dataset | Chronological snapshot parser & bearing-disjoint splitter implemented (`C114`); 1.06 GB download deferred. |
