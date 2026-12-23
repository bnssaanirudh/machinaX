-- MachinaSense-X v0.5 PostgreSQL Migration 004: Reliability Lab, Persistent Revocation,
-- Governance Registry, Operator Feedback & Experiment Runs (C161, C166, C167).
-- Preserves strict tenant_id isolation and read-only advisory invariants.

CREATE TABLE IF NOT EXISTS revoked_tokens (
    jti VARCHAR(128) PRIMARY KEY,
    expires_at_s DOUBLE PRECISION NOT NULL,
    revoked_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_revoked_tokens_exp
    ON revoked_tokens(expires_at_s);

CREATE TABLE IF NOT EXISTS governance_models (
    model_id VARCHAR(128) PRIMARY KEY,
    split_hash VARCHAR(128) NOT NULL,
    state VARCHAR(32) NOT NULL,
    metrics_json JSONB NOT NULL,
    approvals_json JSONB NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS operator_feedback (
    feedback_id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL REFERENCES organizations(tenant_id),
    diagnostic_id VARCHAR(64) NOT NULL REFERENCES diagnostics(diagnostic_id),
    actor_id VARCHAR(128) NOT NULL,
    actor_role VARCHAR(32) NOT NULL,
    verdict VARCHAR(32) NOT NULL CHECK (verdict IN ('CONFIRMED', 'FALSE_POSITIVE', 'INCONCLUSIVE', 'SENSOR_FAULT')),
    note TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_feedback_tenant_diag
    ON operator_feedback(tenant_id, diagnostic_id, created_at DESC);

CREATE TABLE IF NOT EXISTS reliability_experiments (
    run_id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL REFERENCES organizations(tenant_id),
    asset_id VARCHAR(128),
    actor_id VARCHAR(128) NOT NULL,
    fault_mode VARCHAR(64) NOT NULL,
    seed INTEGER NOT NULL,
    n_samples INTEGER NOT NULL,
    summary_json JSONB NOT NULL,
    record_digest VARCHAR(128) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_rel_exp_tenant_time
    ON reliability_experiments(tenant_id, created_at DESC);

-- Widen diagnostics.acquisition_type for suffixed corrupted replay labels (e.g. synthetic_fixture_corrupted_all_missing, 39 chars)
ALTER TABLE diagnostics ALTER COLUMN acquisition_type TYPE VARCHAR(64);

INSERT INTO schema_migrations (version, description)
    VALUES (4, 'v05_reliability_lab_revocation_governance_feedback')
    ON CONFLICT (version) DO NOTHING;
