-- MachinaSense-X v1.0 PostgreSQL Migration 006: Composite Performance Indexes (C188).
-- Strictly additive & idempotent (zero destructive migrations).

CREATE INDEX IF NOT EXISTS idx_assets_tenant_status
    ON assets(tenant_id, status, asset_id);

CREATE INDEX IF NOT EXISTS idx_diagnostics_tenant_model_time
    ON diagnostics(tenant_id, model_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_incidents_tenant_state_time
    ON incident_reports(tenant_id, state, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_alerts_tenant_asset_state
    ON alerts(tenant_id, asset_id, state, created_at DESC);

INSERT INTO schema_migrations (version, description)
    VALUES (6, 'v1_composite_performance_indexes')
    ON CONFLICT (version) DO NOTHING;
