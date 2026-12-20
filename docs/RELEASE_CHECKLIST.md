# MachinaSense-X Release Checklist & Remaining Work (C60, C99, C100)

## Architecture Flow

```mermaid
flowchart LR
    Raw["Raw Source Manifest (SHA-256)"] --> Split["Frozen Blocked/Group Split (Guard Gap)"]
    Split --> Prep["Train-Only Scaling & Quality Bounds"]
    Prep --> Base["Classical Baselines (LR / RF / HGB)"]
    Prep --> Deep["1D-CNN / GRU / TCN / Multirate / Graph"]
    Deep --> Fusion["Mask-Aware / Quality-Gated Fusion"]
    Fusion --> Cal["Cal-Only Temp Scale + Conformal + Selective Gate"]
    Cal --> Rec["Sealed Canonical PredictionRecord (SHA-256)"]
    Rec --> Store["WAL SQLite Audit + Outbox + Hash Chain"]
    Rec --> API["Read-Only FastAPI (RBAC, Rate/Size Limits)"]
    API --> UI["Streamlit Operator Advisory Dashboard"]
    Rec --> Audit["Independent 2nd-Process Metric Recomputer"]
```

## Release Readiness Checklist

- [x] Isolated git branch `feat/machinasense-x-v1`, unrelated user files untouched
- [x] Locked Python 3.12 dependency file (`requirements.lock`, 122 pkgs)
- [x] Versioned JSON schemas (`schemas/*.v1.schema.json`) validated with strict Pydantic rejection tests
- [x] Real UCI Hydraulic Systems 447 ingested, hashed, audited, split with guard gaps
- [x] Separate synthetic UCI AI4I 2020 (10,000 rows) executed with zero pooling and strict leakage guards
- [x] Classical, deep MVP, fusion comparators, SSL, multirate, sensor graph, context reliability, and causal EMA implemented & exercised on real UCI 447
- [x] Calibration-only regularized temperature scaling (v1.1), split conformal, risk-coverage/AURC, 12-mode corruption suite, non-causal occlusion attribution
- [x] Read-only FastAPI (RBAC, size/rate limits, sanitized validation errors), Streamlit dashboard, WAL SQLite audit store, immutable model registry with rollback, alert policy, 5-state drift FSM
- [x] Local CPU batch-1 benchmark + `torch.export.pt2` exact parity + dynamic INT8 regression audit (retain FP32)
- [x] Literature/prior-art map with verified DOIs/arXiv IDs + private confidential IP dossier
- [x] **VERIFIED:** Docker Compose live build + non-root (`uid=10001`) `api` & `dashboard` healthchecks (`UP_EXIT=0`), live-serving immutable `cnn1d_uci447@1.1.0` `ModelBundle` (`:ro` mount, `temp_scale_v1_1_reg`)
- [x] **VERIFIED:** `pytest 9.2.0` + `pip-audit` **`0` vulnerabilities across 122 packages** + `scripts/run_local_ci.py` parity runner
- [x] **VERIFIED:** Real synthetic AI4I tuned `balanced_pytorch_mlp` (`PR-AUC=0.7974`, `14` FA) + interactive AI4I/C-MAPSS/CWRU dashboard modes (headless `AppTest` passing)
- [x] **VERIFIED (public mirror):** Real NASA C-MAPSS `FD001–FD004` (`707` test engines, `random_truncation` + locally-weighted `capped145` conformal widths `-49%` to `-80%`, `FD001` GRU RMSE `20.58`); official `data.nasa.gov` returned HTTP `403` on re-probe
- [x] **VERIFIED:** Official CWRU 12 kHz bearing corpus (`28` `.mat` files, load-disjoint `0→3 HP`) + 3-seed `HYD VS1 → CWRU DE` transfer (`0.9340 → 0.9626`, `+0.0286`); unseen fault diameter `0.007"→0.014"` collapsed raw CNN (`0.4390`), recovered by RMS-normalized FFT/envelope RF (`0.7462`, `+0.3072`)
- [x] **VERIFIED:** Protocol `v1.2` (`aug_prob=0.65`) & `v1.3` (`aug_prob=0.30`, 24 ep) quality-augmented 3-seed fusion (`qg` clean F1 `0.693 → 0.802`, `missing_6ch` AURC `0.352`, `compound_sev_0_8` `0.390` at `v1.2`)
- [x] **VERIFIED:** Thread-safe SQLite audit (`check_same_thread=False` + `RLock`), single-thread 500-cycle sustained stream (`RSS +8.1 MB`, p99 `75.3 ms`), online WAL backup/restore, corrupt bundle rollback, JSONL tamper detection, and offline read-only MQTT security contract (`src/machinasense/replay/mqtt_adapter.py`)
- [x] **VERIFIED:** Remote GitHub Actions CI (`ubuntu-latest`, [run `50617655918`](https://github.com/bnssaanirudh/machinaX/actions/runs/50617655918) on `43f93fc`): Ruff, mypy, 100-ticket register validation, offline `pytest`, independent Stage I `verify_evidence.py`, `pip-audit --local --skip-editable`, and non-root `docker build` all **PASS** (`docs/IP_EVIDENCE_DOSSIER.md` strictly excluded from `origin/main`)
- [x] **VERIFIED:** Real-cycle UCI 447 ASGI smoke check (`scripts/smoke_docker.py --local-asgi` on `uci_hydraulic_447_c0000`, `abstain: false`, `joint_min_confidence: 0.7238`, sealed digest verified; flatline & all-missing abstain `UNKNOWN`)
- [ ] **BLOCKED:** Live MQTT/OPC-UA industrial broker/PLC qualification (C82; offline contract hardened & tested) & external target edge device qualification (C87; local host CPU only)
- [ ] **NOT VERIFIED:** Official `data.nasa.gov` checksum cross-verification (HTTP `403` on re-probe) & Paderborn multi-RAR download (Zenodo dropped after `27.4/173.9 MB`)
- [ ] **NOT VERIFIED:** Legal patentability/FTO search & external industrial field-fleet validation

## Bug Backlog / Remaining Engineering Priorities

1. **P1 (Optional Hardware/Protocol):** Connect an authorized isolated target edge device (`C87`) and/or live MQTT/OPC-UA broker (`C82`) if field-edge qualification is required.
2. **P1 (Data Provenance):** Cross-verify C-MAPSS SHA-256 against `data.nasa.gov` if HTTP `403` lifts; optionally evaluate unseen-bearing-unit splits on Paderborn or neural FFT-envelope encoders on CWRU.
3. **P2 (Container & IP):** Pin exact package versions in `Dockerfile` against `requirements.lock`, run `scripts/smoke_docker.py` in full Compose mode when Docker Desktop is running, and engage a qualified patent practitioner for private review of local `docs/IP_EVIDENCE_DOSSIER.md`.
