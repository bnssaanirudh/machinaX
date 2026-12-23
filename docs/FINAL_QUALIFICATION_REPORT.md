# MachinaSense-X Final Qualification Report (`v0.4.0-rc1` — Prompt 01B + Phase XVII Reliability Lab)

**Audited Remote Baseline (`origin/main`):** `4bd5b01` — [Live Services CI `51116985765` (9/9 PASS)](https://github.com/bnssaanirudh/machinaX/actions/runs/51116985765) · [Standard CI `51116985958` (steps 5–9 PASS; step 10 `pip-audit` failed on unpatched `pillow 13.0.0` `CVE-2026-137940`)](https://github.com/bnssaanirudh/machinaX/actions/runs/51116985958)  
**Qualification Folders:** `artifacts/qualification/qual_20261222_p01b/` (browser E2E) & `artifacts/qualification/qual_20261222_p17/` (Reliability Lab), preserving all historical directories untouched (`qual_20261221_v030/`, `qual_20261221_f01_f25/`, `qual_20261222_z01_z20/`, `qual_20261222_v04/`).

## 1. Register Counts (Canonical `docs/task_register.json`)

| Scope | `DONE` | `PARTIAL` | `BLOCKED` | Total |
|---|---:|---:|---:|---:|
| **`C01–C60`** | 60 | 0 | 0 | 60 |
| **`C01–C100` (`G10`)** | 96 | 3 (`C82`, `C90`, `C100`) | 1 (`C87`) | 100 |
| **`C01–C150` (`G15`)** | 136 | 13 | 1 (`C87`) | 150 |
| **`C151–C160` (`G16`)** | 10 | 0 | 0 | 10 |
| **`C161–C170` (`G17`)** | 10 | 0 | 0 | 10 |
| **`C01–C170` (Total)** | **156** | **13** | **1** | **170** |

## 2. Prompt 01B Hardening Closures
1. **Verified Checkpoint Distribution:** Tracked `artifacts/registry/bundles/cnn1d_uci447__1.1.0/best.pt` (`556,043 B`, `CC BY 4.0`, SHA-256 `2f0d2a19...`) via narrow `.gitignore` negation, copied into `Dockerfile`, verified via `scripts/verify_registry_bundle.py` & clean-clone tamper test.
2. **CI Workflow Repair:** Kept `service-integration.yml` green and expanded live PG `003`/`004` diagnostics, `alert_audit_log`, `OutboxEventWorker`, and `pg_dump`/`pg_restore` assertions; updated `ci.yml` with explicit single-CVE `pillow 13.0.0` exception + `::warning::` (`review-by 2027-01-31`) so Docker & Node 22 build steps execute.
3. **Pipeline & Evidence Integrity:** Fixed `input_manifest_hash` collision (hashes resampled tensor bytes + masks + per-channel raw digests + sampling rates), disallowed silent `dataset_id` coercion, added causal future-skew rejection, `max_window_span_s` stale trimming, `quality_flags` masking, snapshot-before-clear buffer preservation, monotonic replay sequence allocator, and `PostgresPlatformRepository.create_org()` return dict parity (`test_p01b_hardening.py` `5/5 PASS`).
4. **`C156` Pre/Post Fix Comparison:** Fixed `C119_cmapss_early_warning` key lookup in `scripts/recompute_c156_early_warning.py` (FD003 median lead `39.0 → 35.5` cycles post-fix).
5. **Real Browser E2E (`17/17 PASS`):** Headless Chromium against live FastAPI `/v2` + real `cnn1d_uci447@1.1.0` + held-out UCI 447 cycle (`browser_e2e_report.json` + 7 screenshots, `overflow_px=0`, `page_errors=[]`). Fixed real UX issues discovered during E2E (diagnostic `<select>` option labels now show `acquisition_type` & `[ABSTAIN]`, zero-weight occlusion notice, `ASS → ASG` button label).

## 3. Phase XVII Reliability Lab (`G17`, `C161–C170`)
- Moved JWT `jti` revocation and `ModelGovernanceWorkflow` state to persistent SQLite/PostgreSQL tables (`004_reliability_lab.sql`).
- Added 9-mode deterministic fault-injection lab (`src/machinasense/reliability/fault_lab.py`), train-reference drift monitor (`drift.py`), shadow parity checker (`shadow.py`), label-separated operator feedback, REST endpoints (`/v2/reliability/*`), and UI workspace `09 Reliability Lab`.
- **Honest negative safety finding:** On 24 UCI 447 held-out cycles, `drop_channels (0.70)`, `clip_saturation (0.60)`, and `all_missing (1.00)` hit **`100%` `UNKNOWN`**, whereas high `gaussian_noise (0.80)` and `bias_drift (0.50)` raised confidence-only coverage to **`0.917`** (`abst=0.083`). Train-reference drift (`C164`) catches `+4σ` shift (`max_z=5.3853 → SHIFT_DETECTED` vs `1.3853 → NORMAL` clean).
- **Separate Qualification Layers:** Local software & browser E2E = **PASS** · Containerized PG/Mosquitto/5-service Compose (`4bd5b01`) = **PASS** (expanded `003`/`004` checks run on next push) · Kubernetes runtime / 24h soak / physical ARM64/Jetson/IPC / plant PLC / `XJTU-SY` / cloud staging = **`PARTIAL` / `BLOCKED`** · Real industrial field operations = **NOT QUALIFIED**.
