# Container & Supply-Chain Security Qualification (`C215`)

## 1. Production Deployment Consistency Fixed
- **Previous Gap (`v1.0.0-rc2`):** `Dockerfile.api` eliminated `pillow 13.0.0` (`CVE-2026-137940`), **but `infra/docker-compose.prod.yml` still built the legacy full `Dockerfile`** containing `streamlit` & `matplotlib` (and therefore `pillow`).
- **Fixed (`v1.0.0-rc3`):** `infra/docker-compose.prod.yml` now builds **`dockerfile: Dockerfile.api`** directly with hardened runtime flags:
  - `user: "10001:10001"` (non-root)
  - `read_only: true` + `tmpfs: [/tmp]`
  - `cap_drop: [ALL]` + `security_opt: [no-new-privileges:true]`
  - `mem_limit: 1536m`, `cpus: "2.0"`
- **Remote CI Enforcement:** `.github/workflows/service-integration.yml` runs `docker compose -f infra/docker-compose.prod.yml exec -T api python -c "import importlib.util; assert importlib.util.find_spec('PIL') is None"` against the **actual deployed Compose `api` container**.

## 2. Full Legacy Image & Dev Environment Disclosure
- PyPI latest `pillow` remains **`13.0.0`** (`fix_versions=[]`) as of 2026-12-23.
- The **legacy full `Dockerfile`** (which exposes Streamlit port `8501`) and local dev venv still install `streamlit`/`matplotlib` → transitive `pillow 13.0.0`. The explicit single-CVE warning exception (`review-by 2027-01-31`) remains visible in `.github/workflows/ci.yml` — never suppressed or hidden.

## 3. Model Bundle & Artifact Supply Chain
- **Zero-Pickle Policy:** `cnn1d_uci447@1.1.0`, `xgb_uci447@1.0.0`, and `ensemble_uci447@1.0.0` contain zero `.pkl`/`.joblib` files; enforced by `test_c202_all_three_zero_pickle_bundles_verify_and_abstain` and SHA-256 verification at load time.
- **SBOM & Static Analysis:** CycloneDX 1.5 SBOM (`artifacts/security/sbom.cdx.json`), Bandit `0 HIGH / 0 MEDIUM / 11 LOW` (`bandit_v1.json`). Container registry Trivy/Grype scan remains pending external registry setup.
