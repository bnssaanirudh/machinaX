-- MachinaSense-X Incident Command Center PostgreSQL Migration 010:
-- Isolated tenant-scoped demo sessions and immutable run evidence links (MX-H01, MX-H05).
-- Strictly additive & idempotent. Does not mutate historical diagnostics or operator records.

CREATE TABLE IF NOT EXISTS demo_sessions (
    session_id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL REFERENCES organizations(tenant_id),
    asset_id VARCHAR(128) NOT NULL,
    title VARCHAR(160) NOT NULL,
    created_by VARCHAR(128) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'CREATED',
    active_step VARCHAR(48) NOT NULL DEFAULT 'baseline',
    reset_count INTEGER NOT NULL DEFAULT 0,
    created_at DOUBLE PRECISION NOT NULL,
    updated_at DOUBLE PRECISION NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_demo_sessions_tenant_time
    ON demo_sessions(tenant_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS demo_session_runs (
    run_id VARCHAR(64) PRIMARY KEY,
    session_id VARCHAR(64) NOT NULL REFERENCES demo_sessions(session_id) ON DELETE CASCADE,
    tenant_id VARCHAR(64) NOT NULL REFERENCES organizations(tenant_id),
    asset_id VARCHAR(128) NOT NULL,
    scenario_id VARCHAR(64) NOT NULL,
    seed INTEGER NOT NULL DEFAULT 42,
    severity DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    provenance_label VARCHAR(128) NOT NULL,
    synthetic_or_demo BOOLEAN NOT NULL DEFAULT TRUE,
    diagnostic_id VARCHAR(64),
    alert_id VARCHAR(64),
    record_digest VARCHAR(128),
    model_id VARCHAR(128),
    registry_generation BIGINT,
    summary_json JSONB NOT NULL,
    created_at DOUBLE PRECISION NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_demo_session_runs_session_time
    ON demo_session_runs(session_id, created_at ASC);

INSERT INTO schema_migrations (version, description)
    VALUES (10, 'hackathon_incident_command_center_sessions')
    ON CONFLICT (version) DO NOTHING;
