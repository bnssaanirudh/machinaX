# MachinaSense-X `v1.0.0-rc2` Security Report (`C187`, `C208`)

**Audit Date:** 2026-12-23 · **API Version:** `1.0.0-rc2`

## 1. Automated Static Analysis (`Bandit`) & Supply Chain
- **Artifact:** `artifacts/qualification/qual_20261223_v1/bandit_v1.json` — **`0 HIGH · 0 MEDIUM · 11 LOW`** across `15,189` LOC (`nosec: 0`). Breakdown: 10 benign `B101` asserts + 1 false-positive `B105` (`"token_type": "bearer"`).
- **Zero-Pickle Model Bundles (`C202`):** ALL three registry bundles (`cnn1d_uci447@1.1.0`, `xgb_uci447@1.0.0`, `ensemble_uci447@1.0.0`) contain **ZERO `.pkl` / `.joblib` files**. Linear weights = pure canonical LF JSON; XGBoost = native JSON boosters; CNN1D = `torch.load(..., weights_only=True)`. Enforced automatically by `test_c202_all_three_zero_pickle_bundles_verify_and_abstain`.

## 2. `pillow 13.0.0` Advisory (`CVE-2026-137940`) Remediation Status (`C208`)
- **Upstream PyPI Check (2026-12-23):** Latest release on PyPI is still **`13.0.0`** (`fix_versions=[]`).
- **Lean API Container Separation:** Added **`Dockerfile.api`** (omitting `streamlit` and `matplotlib`), verified in CI (`assert importlib.util.find_spec('PIL') is None`) — the **slim production API container does NOT contain `pillow` or `CVE-2026-137940`**.
- **Full Legacy Profile (`Dockerfile` + dev venv):** Still retains `streamlit`/`matplotlib` for the legacy Streamlit app; therefore the explicit single-CVE warning exception (`review-by 2027-01-31`) remains in `.github/workflows/ci.yml` — **never hidden or suppressed**.

## 3. Core Controls & Residual Risks
- **Controls:** `scrypt` password hashing, HS256 JWT + DB-backed `revoked_tokens` (verified cross-process across 2 OS `uvicorn` replicas in `test_c205`), RBAC `ROLE_RANK`, `human_approved=true` gate on model promotion (`POST /v2/registry/promote`) and incident approval, `POST /v2/demo/reset` restricted to non-prod `demo_org` `admin`, sliding-window `429`, `413` body cap, `X-Request-ID`, `nosniff`/`DENY`/`no-referrer`/`Permissions-Policy`/`no-store`, sanitized `422` errors, tight CORS, `CHECK(read_only=1)` / `CHECK(advisory_only=1)`, `actuation_enabled=false`.
- **Residual Risks:** Per-process rate limiter & pipeline locks (see [DISTRIBUTED_PROCESSING_REPORT.md](DISTRIBUTED_PROCESSING_REPORT.md)), no live external OIDC IdP handshake (`C135`), no registry Trivy/Grype scan (`C137`), TLS terminated at reverse proxy/ingress.
