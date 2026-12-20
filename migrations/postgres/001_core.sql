-- MachinaSense-X Production PostgreSQL Core Schema v0.2.0 (C131, C134, C135)
-- Strictly enforces tenant_id isolation across all operational entities.

CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    description TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS organizations (
    tenant_id VARCHAR(64) PRIMARY KEY,
    name VARCHAR(128) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    active BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS users (
    user_id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL REFERENCES organizations(tenant_id),
    username VARCHAR(128) NOT NULL,
    role VARCHAR(32) NOT NULL CHECK (role IN ('viewer', 'operator', 'reliability_engineer', 'admin', 'org_admin')),
    password_hash TEXT NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, username)
);

CREATE TABLE IF NOT EXISTS assets (
    asset_id VARCHAR(128) NOT NULL,
    tenant_id VARCHAR(64) NOT NULL REFERENCES organizations(tenant_id),
    asset_type VARCHAR(64) NOT NULL,
    display_name VARCHAR(128) NOT NULL,
    location VARCHAR(128) NOT NULL DEFAULT '',
    status VARCHAR(32) NOT NULL DEFAULT 'NORMAL',
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (tenant_id, asset_id)
);

CREATE TABLE IF NOT EXISTS devices (
    device_id VARCHAR(128) NOT NULL,
    tenant_id VARCHAR(64) NOT NULL REFERENCES organizations(tenant_id),
    asset_id VARCHAR(128) NOT NULL,
    protocol VARCHAR(24) NOT NULL CHECK (protocol IN ('mqtt', 'opcua', 'csv', 'json', 'replay')),
    read_only BOOLEAN NOT NULL DEFAULT TRUE CHECK (read_only = TRUE),
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    last_seen_at TIMESTAMPTZ,
    PRIMARY KEY (tenant_id, device_id),
    FOREIGN KEY (tenant_id, asset_id) REFERENCES assets(tenant_id, asset_id)
);

CREATE TABLE IF NOT EXISTS alerts (
    alert_id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL REFERENCES organizations(tenant_id),
    asset_id VARCHAR(128) NOT NULL,
    severity VARCHAR(24) NOT NULL CHECK (severity IN ('INFO', 'WATCH', 'DEGRADED', 'HIGH', 'UNKNOWN')),
    state VARCHAR(24) NOT NULL CHECK (state IN ('OPEN', 'ACKNOWLEDGED', 'ASSIGNED', 'RESOLVED', 'DISMISSED')),
    reason_code VARCHAR(64) NOT NULL,
    message TEXT NOT NULL,
    assignee VARCHAR(128),
    review_note TEXT NOT NULL DEFAULT '',
    advisory_only BOOLEAN NOT NULL DEFAULT TRUE CHECK (advisory_only = TRUE),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    FOREIGN KEY (tenant_id, asset_id) REFERENCES assets(tenant_id, asset_id)
);

CREATE TABLE IF NOT EXISTS outbox_events (
    event_id VARCHAR(128) PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    event_type VARCHAR(64) NOT NULL,
    payload_json JSONB NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'DELIVERED', 'DEAD_LETTER')),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_retry_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_error TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_outbox_pending ON outbox_events(status, next_retry_at);
CREATE INDEX IF NOT EXISTS idx_alerts_tenant_state ON alerts(tenant_id, state, created_at DESC);
INSERT INTO schema_migrations (version, description) VALUES (1, 'core_multitenant_schema') ON CONFLICT (version) DO NOTHING;
