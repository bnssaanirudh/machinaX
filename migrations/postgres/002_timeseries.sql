-- MachinaSense-X Time-Series Telemetry Storage Schema (C132)
-- Compatible with vanilla PostgreSQL and automatically upgrades to TimescaleDB hypertable if installed.

CREATE TABLE IF NOT EXISTS telemetry_points (
    tenant_id VARCHAR(64) NOT NULL,
    asset_id VARCHAR(128) NOT NULL,
    sensor_id VARCHAR(64) NOT NULL,
    sequence BIGINT NOT NULL,
    device_time_s DOUBLE PRECISION NOT NULL,
    ingest_time TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    unit VARCHAR(24) NOT NULL,
    value DOUBLE PRECISION,
    source_protocol VARCHAR(24) NOT NULL,
    acquisition_type VARCHAR(32) NOT NULL,
    quality_flags_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    PRIMARY KEY (tenant_id, asset_id, sensor_id, sequence, ingest_time)
);

CREATE INDEX IF NOT EXISTS idx_telemetry_lookup
    ON telemetry_points (tenant_id, asset_id, sensor_id, device_time_s DESC);

-- Optional TimescaleDB hypertable, compression, and 90-day retention policy
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'timescaledb') THEN
        PERFORM create_hypertable('telemetry_points', 'ingest_time', if_not_exists => TRUE);
        ALTER TABLE telemetry_points SET (
            timescaledb.compress,
            timescaledb.compress_segmentby = 'tenant_id,asset_id,sensor_id'
        );
        PERFORM add_compression_policy('telemetry_points', INTERVAL '7 days', if_not_exists => TRUE);
        PERFORM add_retention_policy('telemetry_points', INTERVAL '90 days', if_not_exists => TRUE);
    END IF;
END $$;

-- Portable minute-bucket aggregation view (works on vanilla PostgreSQL too)
CREATE OR REPLACE VIEW telemetry_1m_summary AS
SELECT
    tenant_id,
    asset_id,
    sensor_id,
    date_trunc('minute', ingest_time) AS bucket_min,
    COUNT(*) AS n_samples,
    AVG(value) AS mean_val,
    MIN(value) AS min_val,
    MAX(value) AS max_val,
    SUM(CASE WHEN value IS NULL THEN 1 ELSE 0 END) AS n_missing
FROM telemetry_points
GROUP BY 1, 2, 3, 4;

INSERT INTO schema_migrations (version, description) VALUES (2, 'timeseries_telemetry_and_retention') ON CONFLICT (version) DO NOTHING;
