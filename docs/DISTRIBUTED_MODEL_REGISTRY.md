# Distributed Model Registry & Coordinated Promotion (`C212`)

## 1. Gap Closed (`v1.0.0-rc2` → `v1.0.0-rc3`)
Previously, `DiagnosticService.active_model_id` lived in process memory and promotion allowed a tenant-scoped `reliability_engineer` to alter the globally shared active model across all tenants.

## 2. Implemented Architecture (`migrations/postgres/007_v1_rc3_distributed.sql`)
- **`model_registry_state`:** Shared single-row `(scope='global', active_model_id, previous_model_id, generation, updated_by, updated_at)` in both PostgreSQL and SQLite WAL.
- **Atomic Compare-And-Swap (`cas_promote_model`):** Uses `SELECT ... FOR UPDATE` (PostgreSQL) / `BEGIN IMMEDIATE` (SQLite) checking `generation == expected_generation`. Stale concurrent writers receive **`HTTP 409 Conflict`** rather than silently clobbering a newer promotion.
- **Global-Admin RBAC Fix:** `POST /v2/registry/promote` and `POST /v2/registry/rollback` now strictly require **`admin`** (global admin) **plus** `human_approved=true`. Tenant-level `reliability_engineer` callers are rejected with **`HTTP 403 Forbidden`**.
- **Cross-Replica Propagation & In-Flight Safety:** `GET /v2/registry/models` and startup call `sync_active_from_store(repo)`; each in-flight `diagnose()` call binds `st = self.select_model(...)` locally once at entry, so switching `active_model_id` mid-request never mixes models inside one prediction or alters historical `PredictionRecord.model_id` provenance.
- **Immutable Audit History:** Every `APPLIED` and `CONFLICT` attempt is recorded in `model_governance_audit` (`GET /v2/registry/audit`).

## 3. Verification
- **Two Separate OS `uvicorn` Processes (`test_c212_global_admin_rbac_cas_conflict_and_cross_replica_sync`):** Verifies `403` for tenant `reliability_engineer`, `200` CAS promote on replica 1, `409 Conflict` on stale generation at replica 2, immediate cross-replica visibility of new `active_model_id` + `generation`, coordinated rollback, and audit rows containing both `APPLIED` and `CONFLICT`.
- **Live PostgreSQL CI (`service-integration.yml`):** Executes `007_v1_rc3_distributed.sql`, `ensure_registry_state`, `cas_promote_model` success + stale-generation conflict, and audit verification.
