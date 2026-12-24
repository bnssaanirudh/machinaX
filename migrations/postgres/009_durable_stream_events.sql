-- Durable stream staging; direct UI replay writes are deliberately not queued.
CREATE TABLE IF NOT EXISTS pending_stream_events (
    tenant_id VARCHAR(64) NOT NULL,
    asset_id VARCHAR(128) NOT NULL,
    sensor_id VARCHAR(64) NOT NULL,
    sequence BIGINT NOT NULL,
    device_time_s DOUBLE PRECISION NOT NULL,
    payload_json JSONB NOT NULL,
    PRIMARY KEY (tenant_id, asset_id, sensor_id, sequence)
);
CREATE INDEX IF NOT EXISTS idx_pending_stream_window
    ON pending_stream_events(tenant_id, asset_id, sensor_id, device_time_s DESC, sequence DESC);
-- Shared sliding-window rate limits (keys are hashed peer addresses, no raw IP stored).
CREATE TABLE IF NOT EXISTS api_rate_limits (
    client_key VARCHAR(64) PRIMARY KEY,
    hits_json JSONB NOT NULL,
    expires_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_api_rate_limits_expiry ON api_rate_limits(expires_at);
INSERT INTO schema_migrations(version, description)
VALUES (9, 'durable_stream_pending_events') ON CONFLICT (version) DO NOTHING;
