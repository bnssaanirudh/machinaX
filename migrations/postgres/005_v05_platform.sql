-- MachinaSense-X v0.5 PostgreSQL Migration 005: Persistent Digital Twins, Maintenance History
-- & Incident Workflow Reports (C175, C178, C179). Strictly tenant-scoped & read-only advisory.

CREATE TABLE IF NOT EXISTS digital_twins (
    tenant_id VARCHAR(64) NOT NULL REFERENCES organizations(tenant_id),
    asset_id VARCHAR(128) NOT NULL,
    asset_type VARCHAR(64) NOT NULL,
    active_model_id VARCHAR(128) NOT NULL,
    state_json JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (tenant_id, asset_id),
    FOREIGN KEY (tenant_id, asset_id) REFERENCES assets(tenant_id, asset_id)
);

CREATE TABLE IF NOT EXISTS maintenance_records (
    record_id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL REFERENCES organizations(tenant_id),
    asset_id VARCHAR(128) NOT NULL,
    note TEXT NOT NULL,
    author VARCHAR(128) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    FOREIGN KEY (tenant_id, asset_id) REFERENCES assets(tenant_id, asset_id)
);

CREATE INDEX IF NOT EXISTS idx_maint_tenant_asset
    ON maintenance_records(tenant_id, asset_id, created_at DESC);

CREATE TABLE IF NOT EXISTS incident_reports (
    incident_id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL REFERENCES organizations(tenant_id),
    asset_id VARCHAR(128) NOT NULL,
    diagnostic_id VARCHAR(64),
    alert_id VARCHAR(64),
    severity VARCHAR(24) NOT NULL,
    state VARCHAR(24) NOT NULL DEFAULT 'OPEN',
    advisory_json JSONB NOT NULL,
    approved_by VARCHAR(128),
    record_digest VARCHAR(128) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    FOREIGN KEY (tenant_id, asset_id) REFERENCES assets(tenant_id, asset_id)
);

CREATE INDEX IF NOT EXISTS idx_incidents_tenant_asset
    ON incident_reports(tenant_id, asset_id, created_at DESC);

INSERT INTO schema_migrations (version, description)
    VALUES (5, 'v05_digital_twins_maintenance_incidents')
    ON CONFLICT (version) DO NOTHING;
