-- MachinaSense-X v1.0.0-rc4 PostgreSQL Migration 008:
-- Lease Fencing Tokens (C222) for stale-worker write protection.
-- Strictly additive & idempotent.

ALTER TABLE asset_leases
    ADD COLUMN IF NOT EXISTS fencing_token BIGINT NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS lease_fenced_events (
    tenant_id VARCHAR(64) NOT NULL,
    asset_id VARCHAR(128) NOT NULL,
    window_id VARCHAR(128) NOT NULL,
    fencing_token BIGINT NOT NULL,
    owner_id VARCHAR(128) NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (tenant_id, asset_id, window_id)
);

INSERT INTO schema_migrations (version, description)
    VALUES (8, 'v1_rc4_lease_fencing_tokens')
    ON CONFLICT (version) DO NOTHING;
