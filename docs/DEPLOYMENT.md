# MachinaSense-X Local Deployment & Operator Runbook

## 1. Environment & Quick Verification

- **Verified local environment:** Windows 11, CPython 3.12.13 (`.venv`), CPU-only (12 logical CPUs, ~15.65 GiB RAM, no GPU), 122 locked packages in `requirements.lock`.
- **Install:**
  ```powershell
  uv venv --python 3.12 .venv
  uv pip install --python .venv/Scripts/python.exe --extra-index-url https://download.pytorch.org/whl/cpu --index-strategy unsafe-best-match -e ".[dev]"
  ```
- **Verify code & register:**
  ```powershell
  .venv/Scripts/python.exe -m ruff check src tests scripts app
  .venv/Scripts/python.exe -m mypy src/machinasense
  .venv/Scripts/python.exe scripts/register_tool.py validate
  .venv/Scripts/python.exe -m pytest tests/unit tests/integration -q
  ```

## 2. Reproducible Pipeline Commands

```powershell
# 1. Fetch real UCI Hydraulic 447 (or generate offline synthetic fixture)
.venv/Scripts/python.exe scripts/fetch_data.py --dataset uci_hydraulic_447 --raw-dir data/raw
.venv/Scripts/python.exe scripts/fetch_data.py --dataset fixture_hydraulic --fixture-dir data/fixtures/hydraulic

# 2. Stage I (C05-C08 + Gate G1) + independent second-process audit
.venv/Scripts/python.exe scripts/run_stage1.py --data-dir data/raw/uci_hydraulic_447/extracted --output-dir artifacts/runs/stage1_uci447_seed42 --block-size 20 --guard-gap 2 --seed 42 --gate-out artifacts/gates
.venv/Scripts/python.exe scripts/verify_evidence.py --stage1-dir artifacts/runs/stage1_uci447_seed42

# 3. Stage II MVP deep models (C11-C17 + Gate G2) + audit
.venv/Scripts/python.exe scripts/run_stage2.py --data-dir data/raw/uci_hydraulic_447/extracted --output-dir artifacts/runs/stage2_uci447_seed42 --split-manifest artifacts/runs/stage1_uci447_seed42/split_manifest.json --target-len 120 --epochs 20 --batch-size 32 --seed 42 --gate-out artifacts/gates --stage1-summary artifacts/runs/stage1_uci447_seed42/stage1_summary.json
.venv/Scripts/python.exe scripts/run_advanced_stages.py --stage verify2 --output-dir artifacts/runs/stage2_uci447_seed42

# 4. Stage III trustworthy diagnostic suite (C21-C32 + Gate G3)
.venv/Scripts/python.exe scripts/run_stage3.py --data-dir data/raw/uci_hydraulic_447/extracted --output-dir artifacts/runs/stage3_uci447_seed42 --split-manifest artifacts/runs/stage1_uci447_seed42/split_manifest.json --target-len 60 --epochs 12 --seed 42 --gate-out artifacts/gates

# 5. Stage VI 3-seed matrix, Stage VII extensions, Stage VIII reliability
.venv/Scripts/python.exe scripts/run_advanced_stages.py --stage matrix --output-dir artifacts/runs/matrix_uci447_3seed --epochs 12
.venv/Scripts/python.exe scripts/run_advanced_stages.py --stage stage7 --output-dir artifacts/runs/stage7_uci447_seed42 --epochs 8 --seed 42
.venv/Scripts/python.exe scripts/run_advanced_stages.py --stage stage8 --output-dir artifacts/runs/stage8_uci447_seed42

# 6. Execute notebooks into separate artifacts/notebooks/ directory
.venv/Scripts/python.exe scripts/run_notebook.py notebooks/N01_data_audit.ipynb --mode full
```

## 3. Local API & Dashboard Demo

```powershell
# Start read-only advisory FastAPI service (local-only mode; binds loopback)
.venv/Scripts/python.exe -m uvicorn machinasense.serving.entrypoint:app --host 127.0.0.1 --port 8000

# Verify health / readiness / models
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/ready
curl http://127.0.0.1:8000/v1/models

# Launch Streamlit operator advisory dashboard (separate terminal)
.venv/Scripts/python.exe -m streamlit run app/dashboard.py --server.port 8501 --server.address 127.0.0.1
```

- **Deployed auth profile:** Set `auth_mode="api_key_rbac"` with external secret tokens mapped to `viewer`, `operator`, or `admin`. Never expose `local_only` mode to an untrusted network and never commit secrets.
- **Container status (C49):** `Dockerfile` (non-root UID `10001`, `HEALTHCHECK` calling `/health`) and `docker-compose.yml` (`127.0.0.1` bindings; `api` healthcheck `:8000/health`, `dashboard` override `:8501/_stcore/health`) are **BUILD & LIVE HEALTHCHECK VERIFIED** (`docker compose up -d --wait`, exit `0`; both containers `healthy` as `uid=10001(machina)`).

## 4. Rollback & Backup/Restore Procedure

- **Model rollback:** `LocalModelRegistry.rollback()` verifies the target bundle's `ModelBundle` digest and every file's SHA-256 before switching `registry_state.json`. Corrupt bundles raise `CorruptBundleError` and halt promotion.
- **SQLite audit backup:** With WAL mode active, use SQLite's online backup API (`sqlite3` `backup()`), never raw mid-write copy, then call `SQLiteAuditStore.verify_integrity_chain()` on the restored copy before trusting history.
- **Graceful shutdown:** FastAPI/uvicorn handles SIGTERM/SIGINT cleanly without active actuator connections; no physical equipment state is held.
