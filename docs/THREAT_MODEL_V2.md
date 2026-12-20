# MachinaSense-X Threat Model v2 (C137)

## 1. Security Boundaries & Controls

| Threat | Mitigation Implemented | Verification |
|---|---|---|
| **Equipment actuation / PLC command injection** | Strictly read-only adapters (`ReadOnlyMQTTAdapter.publish`, `ReadOnlyMQTTSubscriber.publish`, `ReadOnlyOPCUAAdapter.write_value/call_method` all raise `PermissionError`); ACLs restrict MQTT subscriber to `read machinasense/readonly/#`; DB `CHECK(read_only=1)` & `CHECK(advisory_only=1)` | `test_phase11_connectivity.py`, `test_recovery_and_tamper.py` |
| **Unsafe model deserialization (pickle RCE, CWE-502)** | Upgraded all 6 `torch.load` calls in `src/machinasense/` to `weights_only=True`; Bandit medium/high scan fixed (`6 -> 0` findings) | `artifacts/security/bandit_report.json` |
| **Cross-tenant data access / IDOR** | Every v2 query & mutation scoped by JWT `tenant_id`; cross-tenant asset/alert reads & updates return HTTP `403`/`404` | `test_phase14_15_platform.py` |
| **Credential leakage / weak passwords** | Salted stdlib `scrypt` password hashes; short-lived HS256 JWT (`900s`) with `jti` revocation; zero committed secrets; env-var secret references only | `src/machinasense/serving/auth.py` |
| **NaN/Inf / malformed payload / DoS** | Strict Pydantic `extra="forbid"`, JSON `parse_constant` rejection, `bool`/non-numeric checks, 2 MB body limit, per-client rate limiting | `test_recovery_and_tamper.py`, `api.py` |
| **Audit / model tampering** | SHA-256 hash chain over indexed cols + canonical JSON, `ModelBundle` digest verification + rollback, second-process JSONL verifier | `test_recovery_and_tamper.py` |
| **Automated unreviewed model promotion / work orders** | Governance enforces human approval (`automated=true` -> `403`); CMMS export requires `human_approved=true` & reviewer identity | `test_phase14_15_platform.py` |
| **Supply-chain visibility** | CycloneDX 1.5 SBOM generated (`artifacts/security/sbom.cdx.json`, 141 components) + `pip-audit --local --skip-editable` in CI | `artifacts/security/` |
| **Confidential IP disclosure** | `docs/IP_EVIDENCE_DOSSIER.md` and `docs/IP_EVIDENCE_DOSSIER_V2.md` strictly excluded from `public-main` / `origin/main` | `git ls-tree` assertions |

## 2. Residual Risks (Honest)
- `local_only` demo profile on `/v1/*` has no authentication (MUST remain loopback-bound).
- `HS256` JWT requires a strong `>=32-byte` `MACHINASENSE_JWT_SECRET` in production; migrate to asymmetric OIDC/JWKS (`RS256`/`ES256`) for enterprise SSO.
- SQLite logical hash chains detect accidental tampering, not compromise of the host OS root key.
- Container vulnerability scanning (`Trivy`/`Grype`) requires an image registry / Docker runner.
