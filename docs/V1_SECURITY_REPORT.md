# MachinaSense-X v1.0 Security Report (`C187`)

**Audit Date:** 2026-12-23 · **API Version:** `1.0.0-rc1`

## 1. Automated Static Analysis (`Bandit`)
- **Artifact:** `artifacts/qualification/qual_20261223_v1/bandit_v1.json`
- **Summary:** **`0 HIGH · 0 MEDIUM · 11 LOW`** across `15,189` LOC (`nosec: 0`, `skipped_tests: 0`)
- **Breakdown of 11 LOW findings:** 10 benign `B101` (`assert`) checks + 1 false-positive `B105` (`"token_type": "bearer"` in `src/machinasense/serving/platform_api.py:317`). Previously discovered 6 `MEDIUM B614` findings were remediated earlier with `torch.load(..., weights_only=True)`.

## 2. Dependency Vulnerability Audit (`pip-audit`)
- **Open Transitive Advisory (Explicitly Disclosed):**
  - Package: **`pillow 13.0.0`** (latest release on PyPI as of `2026-12-22`)
  - IDs: **`CVE-2026-137940` / `GHSA-rr9w-vmjp-9cg9`**
  - Fix status: **`fix_versions=[]`** (no patched release published yet)
  - Reachability: Pulled transitively by `matplotlib` / `streamlit` (legacy dashboard). Neither `PIL` nor `ImageMath` is imported anywhere in `src/`, `app/`, or `scripts/`.
  - CI policy: Explicit single-CVE ignore warning in `.github/workflows/ci.yml` with mandatory **`review-by 2027-01-31`**. All other Python packages pass `pip-audit` cleanly.

## 3. Implemented Security Controls
| Threat Category | Control Implemented | Verification |
|---|---|---|
| **Authentication & Passwords** | `scrypt` salted password hashing, short-lived HS256 JWTs, persistent `revoked_tokens` table surviving restarts | `test_c161` + `service-integration.yml` |
| **Authorization & Tenant Isolation** | `ROLE_RANK` RBAC (`viewer < operator < reliability_engineer < org_admin < admin`), strict `tenant_id` scoping on every `/v2` route | Cross-tenant `403`/`404` integration tests |
| **Abuse / DoS** | `_SlidingWindowRateLimiter` (`429` + `Retry-After`), body-size cap (`413`), bounded dispatcher queues (`platform_worker.py`) | `test_c187_sliding_window_rate_limit_429` + `c183` |
| **HTTP Hardening & CORS** | `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, `Cache-Control: no-store` on `/v2/auth/*`, restricted CORS methods/headers | `test_c184_c187_c189` |
| **Error Hygiene & Correlation** | Sanitized `RequestValidationError` handler returning structured `{error: {code, message, request_id}}`; `X-Request-ID` echoed/generated | `test_c184_c187_c189` |
| **Supply Chain / Artifact Integrity** | SHA-256 verification on every model bundle file (`weights_only=True`), `.gitattributes` binary preservation, CycloneDX 1.5 SBOM (`artifacts/security/sbom.cdx.json`) | `verify_registry_bundle.py` + `c183` |
| **Injection & Read-Only Safety** | Parameterized SQL (`?` SQLite / `%s` psycopg), `CHECK(read_only=1)` on `devices`, `CHECK(advisory_only=1)` on `alerts`, `explain_query()` restricted to `SELECT`, `actuation_enabled=false` | `test_c188` + `c183` |
| **Secret Hygiene** | Production factory fails closed if `MACHINASENSE_JWT_SECRET < 32` chars or DSN missing; zero hardcoded passwords; confidential IP dossiers excluded from `public-main` | `test_production_env_factory_fails_closed` |
| **MQTT Permissions** | Isolated Eclipse Mosquitto `2.0.20` with password auth, anonymous rejected, topic ACL enforcement | `service-integration.yml` (`51316857242`) |

## 4. Residual Risks & Honest Limitations
- In-process rate limiter does not share state across multiple API replicas (requires gateway/Redis rate limiting in multi-replica prod).
- External enterprise OIDC JWKS live handshake (`C135`) and registry container Trivy/Grype scanning (`C137`) have not been run against external infrastructure.
- TLS termination is expected at ingress/reverse proxy; local demo runs over loopback HTTP only.
- See [THREAT_MODEL_V2.md](THREAT_MODEL_V2.md) for STRIDE breakdown and trust boundaries.
