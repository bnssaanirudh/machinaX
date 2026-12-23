-- MachinaSense-X v0.4 PostgreSQL Migration 003: Diagnostics & Alert Audit Log (C151, C152, C158)
-- Preserves strict tenant_id isolation and read-only advisory invariants.

CREATE TABLE IF NOT EXISTS diagnostics (
    diagnostic_id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL REFERENCES organizations(tenant_id),
    asset_id VARCHAR(128) NOT NULL,
    sample_id VARCHAR(128) NOT NULL,
    dataset_id VARCHAR(64) NOT NULL,
    acquisition_type VARCHAR(64) NOT NULL,
    observed_until DOUBLE PRECISION NOT NULL,
    model_id VARCHAR(128) NOT NULL,
    model_hash VARCHAR(128) NOT NULL,
    preprocessing_hash VARCHAR(128) NOT NULL,
    calibration_hash VARCHAR(128) NOT NULL,
    policy_version VARCHAR(64) NOT NULL,
    abstain BOOLEAN NOT NULL,
    mean_valid_fraction DOUBLE PRECISION NOT NULL,
    joint_min_confidence DOUBLE PRECISION NOT NULL,
    record_digest VARCHAR(128) NOT NULL,
    record_json JSONB NOT NULL,
    attribution_json JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    FOREIGN KEY (tenant_id, asset_id) REFERENCES assets(tenant_id, asset_id)
);

CREATE INDEX IF NOT EXISTS idx_diagnostics_tenant_asset_time
    ON diagnostics(tenant_id, asset_id, created_at DESC);

CREATE TABLE IF NOT EXISTS alert_audit_log (
    audit_id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL REFERENCES organizations(tenant_id),
    alert_id VARCHAR(64) NOT NULL REFERENCES alerts(alert_id),
    actor_id VARCHAR(128) NOT NULL,
    actor_role VARCHAR(32) NOT NULL,
    prev_state VARCHAR(24),
    new_state VARCHAR(24) NOT NULL,
    assignee VARCHAR(128),
    review_note TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_alert_audit_tenant_alert
    ON alert_audit_log(tenant_id, alert_id, created_at ASC);

INSERT INTO schema_migrations (version, description)
    VALUES (3, 'v04_diagnostics_and_alert_audit_log')
    ON CONFLICT (version) DO NOTHING;
