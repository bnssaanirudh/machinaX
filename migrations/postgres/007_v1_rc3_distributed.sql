-- MachinaSense-X v1.0.0-rc3 PostgreSQL Migration 007:
-- Distributed Model Registry CAS (C212), Durable Asset Leases & Watermarks (C213).
-- Strictly additive & idempotent.

CREATE TABLE IF NOT EXISTS model_registry_state (
    scope VARCHAR(64) PRIMARY KEY,
    active_model_id VARCHAR(128) NOT NULL,
    previous_model_id VARCHAR(128),
    generation BIGINT NOT NULL DEFAULT 1,
    updated_by VARCHAR(128) NOT NULL DEFAULT 'system',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS model_governance_audit (
    audit_id VARCHAR(64) PRIMARY KEY,
    scope VARCHAR(64) NOT NULL,
    action VARCHAR(32) NOT NULL,
    actor_id VARCHAR(128) NOT NULL,
    from_model_id VARCHAR(128),
    to_model_id VARCHAR(128) NOT NULL,
    expected_generation BIGINT,
    resulting_generation BIGINT,
    outcome VARCHAR(32) NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_model_gov_audit_time
    ON model_governance_audit(scope, created_at DESC);

CREATE TABLE IF NOT EXISTS asset_leases (
    tenant_id VARCHAR(64) NOT NULL REFERENCES organizations(tenant_id),
    asset_id VARCHAR(128) NOT NULL,
    owner_id VARCHAR(128) NOT NULL,
    lease_expires_at TIMESTAMPTZ NOT NULL,
    watermark_time_s DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (tenant_id, asset_id),
    FOREIGN KEY (tenant_id, asset_id) REFERENCES assets(tenant_id, asset_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_diagnostics_unique_sample
    ON diagnostics(tenant_id, asset_id, sample_id);

INSERT INTO schema_migrations (version, description)
    VALUES (7, 'v1_rc3_distributed_registry_and_asset_leases')
    ON CONFLICT (version) DO NOTHING;
