"""Durable multi-tenant platform repository: SQLite standalone edge + PostgreSQL production schema (C131, C132, C134)."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from machinasense.schemas_v2 import TelemetryEnvelopeV2
from machinasense.serving.auth import hash_password


class PlatformRepository:
    """Thread-safe SQLite-backed multi-tenant store mirroring the PostgreSQL schema (C131/C132/C134).

    Also exposes ``get_postgres_migrations()`` and ``build_postgres_connection_check()`` for
    production PostgreSQL (``psycopg`` v3) deployment.
    """

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.db_path), timeout=15.0, isolation_level=None, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA busy_timeout=15000;")
        # SQLite does not apply busy_timeout during initial concurrent WAL header switch;
        # retry briefly so simultaneous multi-process cold boots succeed cleanly (C205).
        for attempt in range(8):
            try:
                self.conn.execute("PRAGMA journal_mode=WAL;")
                break
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() or attempt == 7:
                    raise
                time.sleep(0.05 * (attempt + 1))
        self.conn.execute("PRAGMA foreign_keys=ON;")
        self._migrate_sqlite()

    def _migrate_sqlite(self) -> None:
        stmts = [
            "CREATE TABLE IF NOT EXISTS organizations (tenant_id TEXT PRIMARY KEY, name TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL)",
            "CREATE TABLE IF NOT EXISTS users (user_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, username TEXT NOT NULL, role TEXT NOT NULL, password_hash TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL, UNIQUE(tenant_id, username), FOREIGN KEY(tenant_id) REFERENCES organizations(tenant_id))",
            "CREATE TABLE IF NOT EXISTS assets (tenant_id TEXT NOT NULL, asset_id TEXT NOT NULL, asset_type TEXT NOT NULL, display_name TEXT NOT NULL, location TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'NORMAL', metadata_json TEXT NOT NULL DEFAULT '{}', created_at REAL NOT NULL, PRIMARY KEY(tenant_id, asset_id), FOREIGN KEY(tenant_id) REFERENCES organizations(tenant_id))",
            "CREATE TABLE IF NOT EXISTS devices (tenant_id TEXT NOT NULL, device_id TEXT NOT NULL, asset_id TEXT NOT NULL, protocol TEXT NOT NULL, read_only INTEGER NOT NULL DEFAULT 1 CHECK(read_only=1), enabled INTEGER NOT NULL DEFAULT 1, last_seen_at REAL, PRIMARY KEY(tenant_id, device_id), FOREIGN KEY(tenant_id, asset_id) REFERENCES assets(tenant_id, asset_id))",
            "CREATE TABLE IF NOT EXISTS telemetry_points (tenant_id TEXT NOT NULL, asset_id TEXT NOT NULL, sensor_id TEXT NOT NULL, sequence INTEGER NOT NULL, device_time_s REAL NOT NULL, ingest_time_s REAL NOT NULL, unit TEXT NOT NULL, value REAL, source_protocol TEXT NOT NULL, acquisition_type TEXT NOT NULL, quality_flags_json TEXT NOT NULL, PRIMARY KEY(tenant_id, asset_id, sensor_id, sequence))",
            "CREATE INDEX IF NOT EXISTS idx_tp_lookup ON telemetry_points(tenant_id, asset_id, sensor_id, device_time_s DESC)",
            "CREATE TABLE IF NOT EXISTS alerts (alert_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, asset_id TEXT NOT NULL, severity TEXT NOT NULL, state TEXT NOT NULL, reason_code TEXT NOT NULL, message TEXT NOT NULL, assignee TEXT, review_note TEXT NOT NULL DEFAULT '', advisory_only INTEGER NOT NULL DEFAULT 1 CHECK(advisory_only=1), created_at REAL NOT NULL, updated_at REAL NOT NULL)",
            "CREATE TABLE IF NOT EXISTS alert_audit_log (audit_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, alert_id TEXT NOT NULL, actor_id TEXT NOT NULL, actor_role TEXT NOT NULL, prev_state TEXT, new_state TEXT NOT NULL, assignee TEXT, review_note TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL, FOREIGN KEY(alert_id) REFERENCES alerts(alert_id))",
            "CREATE INDEX IF NOT EXISTS idx_alert_audit_lookup ON alert_audit_log(tenant_id, alert_id, created_at ASC)",
            "CREATE TABLE IF NOT EXISTS diagnostics (diagnostic_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, asset_id TEXT NOT NULL, sample_id TEXT NOT NULL, dataset_id TEXT NOT NULL, acquisition_type TEXT NOT NULL, observed_until REAL NOT NULL, model_id TEXT NOT NULL, model_hash TEXT NOT NULL, preprocessing_hash TEXT NOT NULL, calibration_hash TEXT NOT NULL, policy_version TEXT NOT NULL, abstain INTEGER NOT NULL, mean_valid_fraction REAL NOT NULL, joint_min_confidence REAL NOT NULL, record_digest TEXT NOT NULL, record_json TEXT NOT NULL, attribution_json TEXT, created_at REAL NOT NULL, FOREIGN KEY(tenant_id, asset_id) REFERENCES assets(tenant_id, asset_id))",
            "CREATE INDEX IF NOT EXISTS idx_diag_lookup ON diagnostics(tenant_id, asset_id, created_at DESC)",
            "CREATE TABLE IF NOT EXISTS outbox_events (event_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, event_type TEXT NOT NULL, payload_json TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'PENDING', attempts INTEGER NOT NULL DEFAULT 0, next_retry_at REAL NOT NULL, last_error TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL)",
            "CREATE TABLE IF NOT EXISTS maintenance_records (record_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, asset_id TEXT NOT NULL, note TEXT NOT NULL, author TEXT NOT NULL, created_at REAL NOT NULL)",
            "CREATE TABLE IF NOT EXISTS digital_twins (tenant_id TEXT NOT NULL, asset_id TEXT NOT NULL, asset_type TEXT NOT NULL, active_model_id TEXT NOT NULL, state_json TEXT NOT NULL, updated_at REAL NOT NULL, PRIMARY KEY(tenant_id, asset_id), FOREIGN KEY(tenant_id, asset_id) REFERENCES assets(tenant_id, asset_id))",
            "CREATE TABLE IF NOT EXISTS incident_reports (incident_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, asset_id TEXT NOT NULL, diagnostic_id TEXT, alert_id TEXT, severity TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'OPEN', advisory_json TEXT NOT NULL, approved_by TEXT, record_digest TEXT NOT NULL, created_at REAL NOT NULL, FOREIGN KEY(tenant_id, asset_id) REFERENCES assets(tenant_id, asset_id))",
            "CREATE INDEX IF NOT EXISTS idx_incidents_lookup ON incident_reports(tenant_id, asset_id, created_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_assets_tenant_status ON assets(tenant_id, status, asset_id)",
            "CREATE INDEX IF NOT EXISTS idx_diagnostics_tenant_model_time ON diagnostics(tenant_id, model_id, created_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_incidents_tenant_state_time ON incident_reports(tenant_id, state, created_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_alerts_tenant_asset_state ON alerts(tenant_id, asset_id, state, created_at DESC)",
            "CREATE TABLE IF NOT EXISTS revoked_tokens (jti TEXT PRIMARY KEY, expires_at_s REAL NOT NULL, revoked_at REAL NOT NULL)",
            "CREATE INDEX IF NOT EXISTS idx_revoked_exp ON revoked_tokens(expires_at_s)",
            "CREATE TABLE IF NOT EXISTS governance_models (model_id TEXT PRIMARY KEY, split_hash TEXT NOT NULL, state TEXT NOT NULL, metrics_json TEXT NOT NULL, approvals_json TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '', updated_at REAL NOT NULL)",
            "CREATE TABLE IF NOT EXISTS operator_feedback (feedback_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, diagnostic_id TEXT NOT NULL, actor_id TEXT NOT NULL, actor_role TEXT NOT NULL, verdict TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL, FOREIGN KEY(diagnostic_id) REFERENCES diagnostics(diagnostic_id))",
            "CREATE INDEX IF NOT EXISTS idx_fb_diag ON operator_feedback(tenant_id, diagnostic_id, created_at DESC)",
            "CREATE TABLE IF NOT EXISTS reliability_experiments (run_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, asset_id TEXT, actor_id TEXT NOT NULL, fault_mode TEXT NOT NULL, seed INTEGER NOT NULL, n_samples INTEGER NOT NULL, summary_json TEXT NOT NULL, record_digest TEXT NOT NULL, created_at REAL NOT NULL)",
            "CREATE INDEX IF NOT EXISTS idx_rel_exp ON reliability_experiments(tenant_id, created_at DESC)",
            "CREATE TABLE IF NOT EXISTS model_registry_state (scope TEXT PRIMARY KEY, active_model_id TEXT NOT NULL, previous_model_id TEXT, generation INTEGER NOT NULL DEFAULT 1, updated_by TEXT NOT NULL DEFAULT 'system', updated_at REAL NOT NULL)",
            "CREATE TABLE IF NOT EXISTS model_governance_audit (audit_id TEXT PRIMARY KEY, scope TEXT NOT NULL, action TEXT NOT NULL, actor_id TEXT NOT NULL, from_model_id TEXT, to_model_id TEXT NOT NULL, expected_generation INTEGER, resulting_generation INTEGER, outcome TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL)",
            "CREATE INDEX IF NOT EXISTS idx_model_gov_audit_time ON model_governance_audit(scope, created_at DESC)",
            "CREATE TABLE IF NOT EXISTS asset_leases (tenant_id TEXT NOT NULL, asset_id TEXT NOT NULL, owner_id TEXT NOT NULL, lease_expires_at REAL NOT NULL, watermark_time_s REAL NOT NULL DEFAULT 0.0, fencing_token INTEGER NOT NULL DEFAULT 0, updated_at REAL NOT NULL, PRIMARY KEY(tenant_id, asset_id), FOREIGN KEY(tenant_id, asset_id) REFERENCES assets(tenant_id, asset_id))",
            "CREATE TABLE IF NOT EXISTS lease_fenced_events (tenant_id TEXT NOT NULL, asset_id TEXT NOT NULL, window_id TEXT NOT NULL, fencing_token INTEGER NOT NULL, owner_id TEXT NOT NULL, recorded_at REAL NOT NULL, PRIMARY KEY(tenant_id, asset_id, window_id))",
            "CREATE TABLE IF NOT EXISTS api_rate_limits (client_key TEXT PRIMARY KEY, hits_json TEXT NOT NULL, expires_at REAL NOT NULL)",
            "CREATE INDEX IF NOT EXISTS idx_api_rate_limits_expiry ON api_rate_limits(expires_at)",
            "CREATE TABLE IF NOT EXISTS pending_stream_events (tenant_id TEXT NOT NULL, asset_id TEXT NOT NULL, sensor_id TEXT NOT NULL, sequence INTEGER NOT NULL, device_time_s REAL NOT NULL, payload_json TEXT NOT NULL, PRIMARY KEY(tenant_id, asset_id, sensor_id, sequence))",
            "CREATE INDEX IF NOT EXISTS idx_pending_stream_window ON pending_stream_events(tenant_id, asset_id, sensor_id, device_time_s DESC, sequence DESC)",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_diagnostics_unique_sample ON diagnostics(tenant_id, asset_id, sample_id)",
            "CREATE TABLE IF NOT EXISTS demo_sessions (session_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, asset_id TEXT NOT NULL, title TEXT NOT NULL, created_by TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'CREATED', active_step TEXT NOT NULL DEFAULT 'baseline', reset_count INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, updated_at REAL NOT NULL)",
            "CREATE INDEX IF NOT EXISTS idx_demo_sessions_tenant_time ON demo_sessions(tenant_id, updated_at DESC)",
            "CREATE TABLE IF NOT EXISTS demo_session_runs (run_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, tenant_id TEXT NOT NULL, asset_id TEXT NOT NULL, scenario_id TEXT NOT NULL, seed INTEGER NOT NULL DEFAULT 42, severity REAL NOT NULL DEFAULT 0.0, provenance_label TEXT NOT NULL, synthetic_or_demo INTEGER NOT NULL DEFAULT 1, diagnostic_id TEXT, alert_id TEXT, record_digest TEXT, model_id TEXT, registry_generation INTEGER, summary_json TEXT NOT NULL, created_at REAL NOT NULL, FOREIGN KEY(session_id) REFERENCES demo_sessions(session_id) ON DELETE CASCADE)",
            "CREATE INDEX IF NOT EXISTS idx_demo_session_runs_session_time ON demo_session_runs(session_id, created_at ASC)",
        ]
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                for s in stmts:
                    self.conn.execute(s)
                cols = {str(r[1]) for r in self.conn.execute("PRAGMA table_info(asset_leases)").fetchall()}
                if "fencing_token" not in cols:
                    self.conn.execute("ALTER TABLE asset_leases ADD COLUMN fencing_token INTEGER NOT NULL DEFAULT 0")
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    @staticmethod
    def postgres_migration_files() -> list[Path]:
        root = Path("migrations/postgres")
        return sorted(root.glob("*.sql")) if root.is_dir() else []

    def ping(self) -> bool:
        try:
            with self._lock:
                row = self.conn.execute("SELECT 1").fetchone()
            return bool(row and row[0] == 1)
        except Exception:
            return False

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    def create_org(self, tenant_id: str, name: str) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            self.conn.execute(
                "INSERT OR IGNORE INTO organizations(tenant_id, name, active, created_at) VALUES(?,?,1,?)",
                (tenant_id, name, now),
            )
            row = self.conn.execute("SELECT * FROM organizations WHERE tenant_id=?", (tenant_id,)).fetchone()
        return dict(row)

    def list_orgs(self, *, tenant_id: str, is_global_admin: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            if is_global_admin:
                rows = self.conn.execute("SELECT tenant_id, name, active, created_at FROM organizations ORDER BY tenant_id").fetchall()
            else:
                rows = self.conn.execute("SELECT tenant_id, name, active, created_at FROM organizations WHERE tenant_id=?", (tenant_id,)).fetchall()
        return [dict(r) for r in rows]

    def create_user(self, tenant_id: str, username: str, password: str, role: str) -> dict[str, Any]:
        uid = f"usr_{uuid.uuid4().hex[:12]}"
        pw_hash = hash_password(password)
        now = time.time()
        with self._lock:
            self.conn.execute(
                "INSERT INTO users(user_id, tenant_id, username, role, password_hash, active, created_at) VALUES(?,?,?,?,?,1,?)",
                (uid, tenant_id, username, role, pw_hash, now),
            )
        return {"user_id": uid, "tenant_id": tenant_id, "username": username, "role": role, "active": True}

    def get_user_by_username(self, tenant_id: str, username: str) -> dict[str, Any] | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM users WHERE tenant_id=? AND username=? AND active=1", (tenant_id, username)
            ).fetchone()
        return dict(row) if row else None

    def list_users(self, tenant_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT user_id, tenant_id, username, role, active, created_at FROM users WHERE tenant_id=? ORDER BY username",
                (tenant_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def upsert_asset(self, tenant_id: str, asset_id: str, asset_type: str, display_name: str, *, location: str = "", status: str = "NORMAL", metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        now = time.time()
        mj = json.dumps(metadata or {}, sort_keys=True)
        with self._lock:
            self.conn.execute(
                """INSERT INTO assets(tenant_id, asset_id, asset_type, display_name, location, status, metadata_json, created_at)
                   VALUES(?,?,?,?,?,?,?,?)
                   ON CONFLICT(tenant_id, asset_id) DO UPDATE SET display_name=excluded.display_name, location=excluded.location, status=excluded.status, metadata_json=excluded.metadata_json""",
                (tenant_id, asset_id, asset_type, display_name, location, status, mj, now),
            )
        return self.get_asset(tenant_id, asset_id) or {}

    def list_assets(self, tenant_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute("SELECT * FROM assets WHERE tenant_id=? ORDER BY asset_id", (tenant_id,)).fetchall()
        return [{**dict(r), "metadata": json.loads(r["metadata_json"])} for r in rows]

    def get_asset(self, tenant_id: str, asset_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self.conn.execute("SELECT * FROM assets WHERE tenant_id=? AND asset_id=?", (tenant_id, asset_id)).fetchone()
        return ({**dict(row), "metadata": json.loads(row["metadata_json"])} if row else None)

    def register_device(self, tenant_id: str, device_id: str, asset_id: str, protocol: str) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO devices(tenant_id, device_id, asset_id, protocol, read_only, enabled, last_seen_at) VALUES(?,?,?,?,1,1,?)",
                (tenant_id, device_id, asset_id, protocol, now),
            )
            row = self.conn.execute("SELECT * FROM devices WHERE tenant_id=? AND device_id=?", (tenant_id, device_id)).fetchone()
        return dict(row)

    def list_devices(self, tenant_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute("SELECT * FROM devices WHERE tenant_id=? ORDER BY device_id", (tenant_id,)).fetchall()
        return [dict(r) for r in rows]

    def insert_telemetry_idempotent(self, env: TelemetryEnvelopeV2, *, stream_pending: bool = False) -> bool:
        """Transactional idempotent write into telemetry_points + outbox_events (same tenant only)."""
        ev_id = env.event_key()
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                cur = self.conn.execute(
                    """INSERT OR IGNORE INTO telemetry_points
                       (tenant_id, asset_id, sensor_id, sequence, device_time_s, ingest_time_s, unit, value, source_protocol, acquisition_type, quality_flags_json)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        env.tenant_id, env.asset_id, env.sensor_id, env.sequence, env.device_time_s,
                        env.ingest_time_s, env.unit, env.value, env.source_protocol, env.acquisition_type,
                        json.dumps(list(env.quality_flags)),
                    ),
                )
                inserted = cur.rowcount > 0
                if inserted:
                    self.conn.execute(
                        "INSERT OR IGNORE INTO outbox_events(event_id, tenant_id, event_type, payload_json, status, attempts, next_retry_at, last_error, created_at) VALUES(?,?,?,?, 'PENDING', 0, ?, '', ?)",
                        (ev_id, env.tenant_id, "telemetry.ingested", env.model_dump_json(), time.time(), time.time()),
                    )
                if inserted and stream_pending:
                    lease = self.conn.execute(
                        "SELECT watermark_time_s FROM asset_leases WHERE tenant_id=? AND asset_id=?",
                        (env.tenant_id, env.asset_id),
                    ).fetchone()
                    if lease and float(lease[0]) > 0 and env.device_time_s <= float(lease[0]):
                        stream_pending = False
                if inserted and stream_pending:
                    self.conn.execute(
                        "INSERT INTO pending_stream_events VALUES(?,?,?,?,?,?)",
                        (env.tenant_id, env.asset_id, env.sensor_id, env.sequence, env.device_time_s, env.model_dump_json()),
                    )
                self.conn.execute("COMMIT")
                return inserted
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def insert_telemetry_batch(self, envs: list[TelemetryEnvelopeV2]) -> int:
        """Single-transaction idempotent batch insert (C206 latency optimization)."""
        if not envs:
            return 0
        now_s = time.time()
        inserted_count = 0
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                for env in envs:
                    cur = self.conn.execute(
                        """INSERT OR IGNORE INTO telemetry_points
                           (tenant_id, asset_id, sensor_id, sequence, device_time_s, ingest_time_s, unit, value, source_protocol, acquisition_type, quality_flags_json)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            env.tenant_id, env.asset_id, env.sensor_id, env.sequence, env.device_time_s,
                            env.ingest_time_s, env.unit, env.value, env.source_protocol, env.acquisition_type,
                            json.dumps(list(env.quality_flags)),
                        ),
                    )
                    if cur.rowcount > 0:
                        inserted_count += 1
                        self.conn.execute(
                            "INSERT OR IGNORE INTO outbox_events(event_id, tenant_id, event_type, payload_json, status, attempts, next_retry_at, last_error, created_at) VALUES(?,?,?,?, 'PENDING', 0, ?, '', ?)",
                            (env.event_key(), env.tenant_id, "telemetry.ingested", env.model_dump_json(), now_s, now_s),
                        )
                self.conn.execute("COMMIT")
                return inserted_count
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def pending_stream_events(self, tenant_id: str, asset_id: str, limit_per_channel: int) -> tuple[list[TelemetryEnvelopeV2], int]:
        """Bounded per-channel snapshot of durable, unacknowledged stream events."""
        with self._lock:
            rows = self.conn.execute(
                """SELECT payload_json, total FROM (
                       SELECT payload_json, COUNT(*) OVER () AS total, ROW_NUMBER() OVER (
                           PARTITION BY sensor_id ORDER BY device_time_s DESC, sequence DESC
                       ) AS rn FROM pending_stream_events WHERE tenant_id=? AND asset_id=?
                   ) WHERE rn<=?""",
                (tenant_id, asset_id, limit_per_channel),
            ).fetchall()
        return [TelemetryEnvelopeV2.model_validate_json(r[0]) for r in rows], int(rows[0][1]) if rows else 0

    def get_asset_watermark(self, tenant_id: str, asset_id: str) -> float | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT watermark_time_s FROM asset_leases WHERE tenant_id=? AND asset_id=?",
                (tenant_id, asset_id),
            ).fetchone()
        return float(row[0]) if row else None

    def query_telemetry(self, tenant_id: str, asset_id: str, *, sensor_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            if sensor_id:
                rows = self.conn.execute(
                    "SELECT * FROM telemetry_points WHERE tenant_id=? AND asset_id=? AND sensor_id=? ORDER BY device_time_s DESC LIMIT ?",
                    (tenant_id, asset_id, sensor_id, limit),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM telemetry_points WHERE tenant_id=? AND asset_id=? ORDER BY device_time_s DESC LIMIT ?",
                    (tenant_id, asset_id, limit),
                ).fetchall()
        return [{**dict(r), "quality_flags": json.loads(r["quality_flags_json"])} for r in rows]

    def create_alert(self, tenant_id: str, asset_id: str, severity: str, reason_code: str, message: str) -> dict[str, Any]:
        aid = f"alt_{uuid.uuid4().hex[:12]}"
        now = time.time()
        with self._lock:
            self.conn.execute(
                "INSERT INTO alerts(alert_id, tenant_id, asset_id, severity, state, reason_code, message, assignee, review_note, advisory_only, created_at, updated_at) VALUES(?,?,?,?, 'OPEN', ?, ?, NULL, '', 1, ?, ?)",
                (aid, tenant_id, asset_id, severity, reason_code, message, now, now),
            )
            row = self.conn.execute("SELECT * FROM alerts WHERE alert_id=?", (aid,)).fetchone()
        return dict(row)

    def list_alerts(self, tenant_id: str, *, state: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if state:
                rows = self.conn.execute(
                    "SELECT * FROM alerts WHERE tenant_id=? AND state=? ORDER BY created_at DESC", (tenant_id, state)
                ).fetchall()
            else:
                rows = self.conn.execute("SELECT * FROM alerts WHERE tenant_id=? ORDER BY created_at DESC", (tenant_id,)).fetchall()
        return [dict(r) for r in rows]

    def update_alert(
        self,
        tenant_id: str,
        alert_id: str,
        *,
        state: str | None = None,
        assignee: str | None = None,
        review_note: str | None = None,
        actor_id: str = "operator",
        actor_role: str = "operator",
    ) -> dict[str, Any] | None:
        with self._lock:
            cur = self.conn.execute("SELECT * FROM alerts WHERE tenant_id=? AND alert_id=?", (tenant_id, alert_id)).fetchone()
            if not cur:
                return None
            prev_state = str(cur["state"])
            new_state = state or prev_state
            new_assignee = cur["assignee"] if assignee is None else assignee
            new_note = cur["review_note"] if review_note is None else review_note
            now = time.time()
            self.conn.execute(
                "UPDATE alerts SET state=?, assignee=?, review_note=?, updated_at=? WHERE tenant_id=? AND alert_id=?",
                (new_state, new_assignee, new_note, now, tenant_id, alert_id),
            )
            self.conn.execute(
                "INSERT INTO alert_audit_log(audit_id, tenant_id, alert_id, actor_id, actor_role, prev_state, new_state, assignee, review_note, created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (f"aud_{uuid.uuid4().hex[:12]}", tenant_id, alert_id, actor_id, actor_role, prev_state, new_state, new_assignee, new_note, now),
            )
            row = self.conn.execute("SELECT * FROM alerts WHERE tenant_id=? AND alert_id=?", (tenant_id, alert_id)).fetchone()
        return dict(row) if row else None

    def append_alert_audit(
        self,
        *,
        tenant_id: str,
        alert_id: str,
        actor_id: str,
        actor_role: str,
        prev_state: str | None,
        new_state: str,
        assignee: str | None,
        review_note: str,
    ) -> dict[str, Any]:
        aud_id = f"aud_{uuid.uuid4().hex[:12]}"
        now = time.time()
        with self._lock:
            self.conn.execute(
                "INSERT INTO alert_audit_log(audit_id, tenant_id, alert_id, actor_id, actor_role, prev_state, new_state, assignee, review_note, created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (aud_id, tenant_id, alert_id, actor_id, actor_role, prev_state, new_state, assignee, review_note, now),
            )
        return {"audit_id": aud_id, "alert_id": alert_id, "actor_id": actor_id, "prev_state": prev_state, "new_state": new_state, "created_at": now}

    def list_alert_history(self, tenant_id: str, alert_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM alert_audit_log WHERE tenant_id=? AND alert_id=? ORDER BY created_at ASC",
                (tenant_id, alert_id),
            ).fetchall()
        return [dict(r) for r in rows]

    def update_asset_status(self, tenant_id: str, asset_id: str, status: str) -> bool:
        with self._lock:
            cur = self.conn.execute(
                "UPDATE assets SET status=? WHERE tenant_id=? AND asset_id=?",
                (status, tenant_id, asset_id),
            )
        return cur.rowcount > 0

    def save_diagnostic(
        self,
        *,
        tenant_id: str,
        asset_id: str,
        record: dict[str, Any],
        attribution: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        did = f"diag_{uuid.uuid4().hex[:12]}"
        now = time.time()
        q = record.get("quality", {})
        prov = record.get("provenance", {})
        acq = str(prov.get("acquisition_type", "real_lab_rig"))
        with self._lock:
            self.conn.execute(
                """INSERT INTO diagnostics(
                    diagnostic_id, tenant_id, asset_id, sample_id, dataset_id, acquisition_type,
                    observed_until, model_id, model_hash, preprocessing_hash, calibration_hash,
                    policy_version, abstain, mean_valid_fraction, joint_min_confidence,
                    record_digest, record_json, attribution_json, created_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    did, tenant_id, asset_id,
                    str(record.get("sample_id", "")),
                    str(record.get("dataset_id", "")),
                    acq,
                    float(record.get("observed_until", 0.0)),
                    str(record.get("model_id", "")),
                    str(record.get("model_hash", "")),
                    str(record.get("preprocessing_hash", "")),
                    str(record.get("calibration_hash", "")),
                    str(record.get("policy_version", "")),
                    1 if record.get("abstain") else 0,
                    float(q.get("mean_valid_fraction", 0.0)),
                    float(q.get("joint_min_confidence", 0.0)),
                    str(record.get("record_digest", "")),
                    json.dumps(record, sort_keys=True),
                    json.dumps(attribution, sort_keys=True) if attribution is not None else None,
                    now,
                ),
            )
        return {
            "diagnostic_id": did,
            "tenant_id": tenant_id,
            "asset_id": asset_id,
            "acquisition_type": acq,
            "created_at": now,
            "record": record,
            "attribution": attribution,
        }

    def list_diagnostics(self, tenant_id: str, *, asset_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            if asset_id:
                rows = self.conn.execute(
                    "SELECT * FROM diagnostics WHERE tenant_id=? AND asset_id=? ORDER BY created_at DESC LIMIT ?",
                    (tenant_id, asset_id, limit),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM diagnostics WHERE tenant_id=? ORDER BY created_at DESC LIMIT ?",
                    (tenant_id, limit),
                ).fetchall()
        out = []
        for r in rows:
            out.append({
                "diagnostic_id": str(r["diagnostic_id"]),
                "tenant_id": str(r["tenant_id"]),
                "asset_id": str(r["asset_id"]),
                "acquisition_type": str(r["acquisition_type"]),
                "created_at": float(r["created_at"]),
                "record": json.loads(r["record_json"]),
                "attribution": json.loads(r["attribution_json"]) if r["attribution_json"] else None,
            })
        return out

    def get_diagnostic(self, tenant_id: str, diagnostic_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self.conn.execute(
                "SELECT * FROM diagnostics WHERE tenant_id=? AND diagnostic_id=?",
                (tenant_id, diagnostic_id),
            ).fetchone()
        if not r:
            return None
        return {
            "diagnostic_id": str(r["diagnostic_id"]),
            "tenant_id": str(r["tenant_id"]),
            "asset_id": str(r["asset_id"]),
            "acquisition_type": str(r["acquisition_type"]),
            "created_at": float(r["created_at"]),
            "record": json.loads(r["record_json"]),
            "attribution": json.loads(r["attribution_json"]) if r["attribution_json"] else None,
        }

    def claim_outbox_pending(self, *, now_epoch_s: float, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT event_id, attempts, payload_json FROM outbox_events WHERE status='PENDING' AND next_retry_at <= ? ORDER BY created_at ASC LIMIT ?",
                (now_epoch_s, limit),
            ).fetchall()
        return [
            {"event_id": str(r["event_id"]), "attempts": int(r["attempts"]), "payload": json.loads(r["payload_json"])}
            for r in rows
        ]

    def mark_outbox_delivered(self, event_id: str, attempts: int) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE outbox_events SET status='DELIVERED', attempts=?, last_error='' WHERE event_id=?",
                (attempts, event_id),
            )

    def mark_outbox_retry(self, event_id: str, attempts: int, next_retry_epoch_s: float, error_msg: str) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE outbox_events SET attempts=?, next_retry_at=?, last_error=? WHERE event_id=?",
                (attempts, next_retry_epoch_s, error_msg, event_id),
            )

    def mark_outbox_dead_letter(self, event_id: str, attempts: int, error_msg: str) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE outbox_events SET status='DEAD_LETTER', attempts=?, last_error=? WHERE event_id=?",
                (attempts, error_msg, event_id),
            )

    def outbox_counts(self) -> dict[str, int]:
        with self._lock:
            rows = self.conn.execute("SELECT status, COUNT(*) AS cnt FROM outbox_events GROUP BY status").fetchall()
        out = {"PENDING": 0, "DELIVERED": 0, "DEAD_LETTER": 0}
        for r in rows:
            out[str(r["status"])] = int(r["cnt"])
        return out

    def explain_query(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        """Run EXPLAIN QUERY PLAN safely for C188 database index verification."""
        if not sql.strip().upper().startswith("SELECT"):
            raise ValueError("EXPLAIN helper accepts read-only SELECT statements only")
        with self._lock:
            rows = self.conn.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()
        return [dict(r) for r in rows]

    def backup_to(self, dest_path: Path) -> None:
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dst = sqlite3.connect(str(dest_path))
        with self._lock:
            self.conn.backup(dst)
        dst.close()

    # --- Phase XVII (C161, C166, C167): Persistent JWT revocation, governance, feedback & lab runs ---

    def revoke_jti(self, jti: str, expires_at_s: float) -> None:
        now = time.time()
        with self._lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO revoked_tokens(jti, expires_at_s, revoked_at) VALUES(?,?,?)",
                (jti, float(expires_at_s), now),
            )
            self.conn.execute("DELETE FROM revoked_tokens WHERE expires_at_s < ?", (now - 60.0,))

    def is_jti_revoked(self, jti: str) -> bool:
        with self._lock:
            row = self.conn.execute("SELECT 1 FROM revoked_tokens WHERE jti=?", (jti,)).fetchone()
        return row is not None

    def upsert_governance_model(
        self,
        *,
        model_id: str,
        split_hash: str,
        state: str,
        metrics: dict[str, Any],
        approvals: list[dict[str, Any]],
        notes: str = "",
    ) -> None:
        with self._lock:
            self.conn.execute(
                """INSERT INTO governance_models(model_id, split_hash, state, metrics_json, approvals_json, notes, updated_at)
                   VALUES(?,?,?,?,?,?,?)
                   ON CONFLICT(model_id) DO UPDATE SET
                     split_hash=excluded.split_hash, state=excluded.state,
                     metrics_json=excluded.metrics_json, approvals_json=excluded.approvals_json,
                     notes=excluded.notes, updated_at=excluded.updated_at""",
                (model_id, split_hash, state, json.dumps(metrics, sort_keys=True), json.dumps(approvals, sort_keys=True), notes, time.time()),
            )

    def list_governance_models(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT model_id, split_hash, state, metrics_json, approvals_json, notes, updated_at FROM governance_models ORDER BY model_id"
            ).fetchall()
        return [
            {
                "model_id": str(r["model_id"]),
                "dataset_version_hash": str(r["split_hash"]),
                "state": str(r["state"]),
                "metrics_summary": json.loads(r["metrics_json"]),
                "approvals": json.loads(r["approvals_json"]),
                "notes": str(r["notes"]),
                "updated_at": float(r["updated_at"]),
            }
            for r in rows
        ]

    def save_operator_feedback(
        self,
        *,
        tenant_id: str,
        diagnostic_id: str,
        actor_id: str,
        actor_role: str,
        verdict: str,
        note: str = "",
    ) -> dict[str, Any]:
        fid = f"fb_{uuid.uuid4().hex[:12]}"
        now = time.time()
        with self._lock:
            self.conn.execute(
                "INSERT INTO operator_feedback(feedback_id, tenant_id, diagnostic_id, actor_id, actor_role, verdict, note, created_at) VALUES(?,?,?,?,?,?,?,?)",
                (fid, tenant_id, diagnostic_id, actor_id, actor_role, verdict, note, now),
            )
        return {
            "feedback_id": fid,
            "tenant_id": tenant_id,
            "diagnostic_id": diagnostic_id,
            "actor_id": actor_id,
            "actor_role": actor_role,
            "verdict": verdict,
            "note": note,
            "created_at": now,
            "mutates_frozen_evidence": False,
            "triggers_auto_retrain": False,
        }

    def list_operator_feedback(self, tenant_id: str, diagnostic_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM operator_feedback WHERE tenant_id=? AND diagnostic_id=? ORDER BY created_at DESC",
                (tenant_id, diagnostic_id),
            ).fetchall()
        return [dict(r) for r in rows]

    def save_reliability_experiment(
        self,
        *,
        tenant_id: str,
        asset_id: str | None,
        actor_id: str,
        fault_mode: str,
        seed: int,
        n_samples: int,
        summary: dict[str, Any],
        record_digest: str,
    ) -> dict[str, Any]:
        rid = f"rel_{uuid.uuid4().hex[:12]}"
        now = time.time()
        with self._lock:
            self.conn.execute(
                "INSERT INTO reliability_experiments(run_id, tenant_id, asset_id, actor_id, fault_mode, seed, n_samples, summary_json, record_digest, created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (rid, tenant_id, asset_id, actor_id, fault_mode, int(seed), int(n_samples), json.dumps(summary, sort_keys=True), record_digest, now),
            )
        return {
            "run_id": rid,
            "tenant_id": tenant_id,
            "asset_id": asset_id,
            "actor_id": actor_id,
            "fault_mode": fault_mode,
            "seed": int(seed),
            "n_samples": int(n_samples),
            "record_digest": record_digest,
            "summary": summary,
            "created_at": now,
        }

    def list_reliability_experiments(self, tenant_id: str, *, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM reliability_experiments WHERE tenant_id=? ORDER BY created_at DESC LIMIT ?",
                (tenant_id, limit),
            ).fetchall()
        return [
            {
                "run_id": str(r["run_id"]),
                "tenant_id": str(r["tenant_id"]),
                "asset_id": r["asset_id"],
                "actor_id": str(r["actor_id"]),
                "fault_mode": str(r["fault_mode"]),
                "seed": int(r["seed"]),
                "n_samples": int(r["n_samples"]),
                "record_digest": str(r["record_digest"]),
                "summary": json.loads(r["summary_json"]),
                "created_at": float(r["created_at"]),
            }
            for r in rows
        ]

    def get_reliability_experiment(self, tenant_id: str, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self.conn.execute(
                "SELECT * FROM reliability_experiments WHERE tenant_id=? AND run_id=?",
                (tenant_id, run_id),
            ).fetchone()
        if not r:
            return None
        return {
            "run_id": str(r["run_id"]),
            "tenant_id": str(r["tenant_id"]),
            "asset_id": r["asset_id"],
            "actor_id": str(r["actor_id"]),
            "fault_mode": str(r["fault_mode"]),
            "seed": int(r["seed"]),
            "n_samples": int(r["n_samples"]),
            "record_digest": str(r["record_digest"]),
            "summary": json.loads(r["summary_json"]),
            "created_at": float(r["created_at"]),
        }

    # --- Phase XVIII (C175, C178, C179): Persistent digital twins, maintenance & incidents ---

    def save_digital_twin(self, *, tenant_id: str, asset_id: str, asset_type: str, active_model_id: str, state: dict[str, Any]) -> None:
        with self._lock:
            self.conn.execute(
                """INSERT INTO digital_twins(tenant_id, asset_id, asset_type, active_model_id, state_json, updated_at)
                   VALUES(?,?,?,?,?,?)
                   ON CONFLICT(tenant_id, asset_id) DO UPDATE SET
                     active_model_id=excluded.active_model_id, state_json=excluded.state_json, updated_at=excluded.updated_at""",
                (tenant_id, asset_id, asset_type, active_model_id, json.dumps(state, sort_keys=True), time.time()),
            )

    def get_digital_twin_state(self, tenant_id: str, asset_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self.conn.execute(
                "SELECT state_json FROM digital_twins WHERE tenant_id=? AND asset_id=?",
                (tenant_id, asset_id),
            ).fetchone()
        return json.loads(r["state_json"]) if r else None

    def add_maintenance_record(self, *, tenant_id: str, asset_id: str, note: str, author: str) -> dict[str, Any]:
        rid = f"mnt_{uuid.uuid4().hex[:12]}"
        now = time.time()
        with self._lock:
            self.conn.execute(
                "INSERT INTO maintenance_records(record_id, tenant_id, asset_id, note, author, created_at) VALUES(?,?,?,?,?,?)",
                (rid, tenant_id, asset_id, note, author, now),
            )
        return {"record_id": rid, "tenant_id": tenant_id, "asset_id": asset_id, "note": note, "author": author, "created_at": now}

    def list_maintenance_records(self, tenant_id: str, asset_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM maintenance_records WHERE tenant_id=? AND asset_id=? ORDER BY created_at DESC LIMIT ?",
                (tenant_id, asset_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def save_incident_report(
        self,
        *,
        tenant_id: str,
        asset_id: str,
        diagnostic_id: str | None,
        alert_id: str | None,
        severity: str,
        advisory: dict[str, Any],
        record_digest: str,
    ) -> dict[str, Any]:
        iid = f"inc_{uuid.uuid4().hex[:12]}"
        now = time.time()
        with self._lock:
            self.conn.execute(
                "INSERT INTO incident_reports(incident_id, tenant_id, asset_id, diagnostic_id, alert_id, severity, state, advisory_json, approved_by, record_digest, created_at) VALUES(?,?,?,?,?,?,'OPEN',?,NULL,?,?)",
                (iid, tenant_id, asset_id, diagnostic_id, alert_id, severity, json.dumps(advisory, sort_keys=True), record_digest, now),
            )
        return {
            "incident_id": iid,
            "tenant_id": tenant_id,
            "asset_id": asset_id,
            "diagnostic_id": diagnostic_id,
            "alert_id": alert_id,
            "severity": severity,
            "state": "OPEN",
            "advisory": advisory,
            "approved_by": None,
            "record_digest": record_digest,
            "created_at": now,
        }

    def list_incidents(self, tenant_id: str, *, asset_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            if asset_id:
                rows = self.conn.execute(
                    "SELECT * FROM incident_reports WHERE tenant_id=? AND asset_id=? ORDER BY created_at DESC LIMIT ?",
                    (tenant_id, asset_id, limit),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM incident_reports WHERE tenant_id=? ORDER BY created_at DESC LIMIT ?",
                    (tenant_id, limit),
                ).fetchall()
        return [
            {
                "incident_id": str(r["incident_id"]),
                "tenant_id": str(r["tenant_id"]),
                "asset_id": str(r["asset_id"]),
                "diagnostic_id": r["diagnostic_id"],
                "alert_id": r["alert_id"],
                "severity": str(r["severity"]),
                "state": str(r["state"]),
                "advisory": json.loads(r["advisory_json"]),
                "approved_by": r["approved_by"],
                "record_digest": str(r["record_digest"]),
                "created_at": float(r["created_at"]),
            }
            for r in rows
        ]

    def get_incident(self, tenant_id: str, incident_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self.conn.execute(
                "SELECT * FROM incident_reports WHERE tenant_id=? AND incident_id=?",
                (tenant_id, incident_id),
            ).fetchone()
        if not r:
            return None
        return {
            "incident_id": str(r["incident_id"]),
            "tenant_id": str(r["tenant_id"]),
            "asset_id": str(r["asset_id"]),
            "diagnostic_id": r["diagnostic_id"],
            "alert_id": r["alert_id"],
            "severity": str(r["severity"]),
            "state": str(r["state"]),
            "advisory": json.loads(r["advisory_json"]),
            "approved_by": r["approved_by"],
            "record_digest": str(r["record_digest"]),
            "created_at": float(r["created_at"]),
        }

    def approve_incident(self, tenant_id: str, incident_id: str, approver: str) -> dict[str, Any] | None:
        with self._lock:
            cur = self.conn.execute(
                "UPDATE incident_reports SET state='REVIEWED', approved_by=? WHERE tenant_id=? AND incident_id=?",
                (approver, tenant_id, incident_id),
            )
            if cur.rowcount == 0:
                return None
        return self.get_incident(tenant_id, incident_id)

    # --- Phase XXI (C212, C213): Shared Registry CAS, Audit & Durable Asset Leases ---

    def get_registry_state(self, scope: str = "global") -> dict[str, Any] | None:
        with self._lock:
            r = self.conn.execute("SELECT * FROM model_registry_state WHERE scope=?", (scope,)).fetchone()
        return dict(r) if r else None

    def ensure_registry_state(self, active_model_id: str, *, scope: str = "global") -> dict[str, Any]:
        now = time.time()
        with self._lock:
            self.conn.execute(
                "INSERT OR IGNORE INTO model_registry_state(scope, active_model_id, previous_model_id, generation, updated_by, updated_at) VALUES(?,?,NULL,1,'system',?)",
                (scope, active_model_id, now),
            )
            r = self.conn.execute("SELECT * FROM model_registry_state WHERE scope=?", (scope,)).fetchone()
        return dict(r)

    def cas_promote_model(
        self,
        *,
        to_model_id: str,
        expected_generation: int,
        actor_id: str,
        action: str = "PROMOTE",
        scope: str = "global",
    ) -> tuple[bool, dict[str, Any]]:
        """Atomic Compare-And-Swap shared active-model switch across processes (C212)."""
        now = time.time()
        aid = f"mgov_{uuid.uuid4().hex[:12]}"
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                cur_row = self.conn.execute("SELECT * FROM model_registry_state WHERE scope=?", (scope,)).fetchone()
                if cur_row is None:
                    self.conn.execute(
                        "INSERT INTO model_registry_state(scope, active_model_id, previous_model_id, generation, updated_by, updated_at) VALUES(?,?,NULL,1,?,?)",
                        (scope, to_model_id, actor_id, now),
                    )
                    res_gen = 1
                    from_id = None
                    ok = expected_generation in (0, 1)
                    outcome = "APPLIED" if ok else "CONFLICT"
                else:
                    from_id = str(cur_row["active_model_id"])
                    cur_gen = int(cur_row["generation"])
                    if cur_gen != expected_generation:
                        ok = False
                        res_gen = cur_gen
                        outcome = "CONFLICT"
                    else:
                        res_gen = cur_gen + 1
                        self.conn.execute(
                            "UPDATE model_registry_state SET active_model_id=?, previous_model_id=?, generation=?, updated_by=?, updated_at=? WHERE scope=? AND generation=?",
                            (to_model_id, from_id, res_gen, actor_id, now, scope, expected_generation),
                        )
                        ok = True
                        outcome = "APPLIED"
                self.conn.execute(
                    "INSERT INTO model_governance_audit(audit_id, scope, action, actor_id, from_model_id, to_model_id, expected_generation, resulting_generation, outcome, detail, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (aid, scope, action, actor_id, from_id, to_model_id, expected_generation, res_gen, outcome, "" if ok else "generation mismatch", now),
                )
                row = self.conn.execute("SELECT * FROM model_registry_state WHERE scope=?", (scope,)).fetchone()
                self.conn.execute("COMMIT")
                return ok, dict(row) if row else {}
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def list_model_governance_audit(self, scope: str = "global", limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM model_governance_audit WHERE scope=? ORDER BY created_at DESC LIMIT ?",
                (scope, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def acquire_asset_lease(
        self,
        tenant_id: str,
        asset_id: str,
        owner_id: str,
        *,
        ttl_s: float = 30.0,
    ) -> tuple[bool, dict[str, Any]]:
        """Atomic durable per-asset lease with automatic expiry reclaim across processes (C213)."""
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                now = time.time()
                exp = now + max(1.0, ttl_s)
                cur_row = self.conn.execute(
                    "SELECT * FROM asset_leases WHERE tenant_id=? AND asset_id=?",
                    (tenant_id, asset_id),
                ).fetchone()
                if cur_row is None:
                    self.conn.execute(
                        "INSERT INTO asset_leases(tenant_id, asset_id, owner_id, lease_expires_at, watermark_time_s, fencing_token, updated_at) VALUES(?,?,?,?,0.0,1,?)",
                        (tenant_id, asset_id, owner_id, exp, now),
                    )
                    ok = True
                elif str(cur_row["owner_id"]) == owner_id and float(cur_row["lease_expires_at"]) > now:
                    self.conn.execute(
                        "UPDATE asset_leases SET lease_expires_at=?, updated_at=? WHERE tenant_id=? AND asset_id=? AND owner_id=?",
                        (exp, now, tenant_id, asset_id, owner_id),
                    )
                    ok = True
                elif float(cur_row["lease_expires_at"]) <= now:
                    self.conn.execute(
                        "UPDATE asset_leases SET owner_id=?, lease_expires_at=?, fencing_token=fencing_token+1, updated_at=? WHERE tenant_id=? AND asset_id=?",
                        (owner_id, exp, now, tenant_id, asset_id),
                    )
                    ok = True
                else:
                    ok = False
                row = self.conn.execute(
                    "SELECT * FROM asset_leases WHERE tenant_id=? AND asset_id=?",
                    (tenant_id, asset_id),
                ).fetchone()
                self.conn.execute("COMMIT")
                return ok, dict(row) if row else {}
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def advance_asset_watermark(self, tenant_id: str, asset_id: str, owner_id: str, watermark_time_s: float) -> bool:
        now = time.time()
        with self._lock:
            cur = self.conn.execute(
                "UPDATE asset_leases SET watermark_time_s=MAX(watermark_time_s, ?), updated_at=? WHERE tenant_id=? AND asset_id=? AND owner_id=?",
                (float(watermark_time_s), now, tenant_id, asset_id, owner_id),
            )
            return cur.rowcount > 0

    def release_asset_lease(self, tenant_id: str, asset_id: str, owner_id: str) -> bool:
        """Expire lease without deleting row so fencing_token and watermark_time_s remain monotonic."""
        now = time.time()
        with self._lock:
            cur = self.conn.execute(
                "UPDATE asset_leases SET owner_id='', lease_expires_at=?, updated_at=? WHERE tenant_id=? AND asset_id=? AND owner_id=?",
                (now - 1.0, now, tenant_id, asset_id, owner_id),
            )
            return cur.rowcount > 0

    def commit_fenced_window(
        self,
        tenant_id: str,
        asset_id: str,
        window_id: str,
        owner_id: str,
        fencing_token: int,
        watermark_time_s: float,
    ) -> bool:
        """Atomically verify lease owner + fencing_token + expiry before committing a window (C222)."""
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                now = time.time()
                lr = self.conn.execute(
                    "SELECT owner_id, fencing_token, lease_expires_at FROM asset_leases WHERE tenant_id=? AND asset_id=?",
                    (tenant_id, asset_id),
                ).fetchone()
                if (
                    lr is None
                    or str(lr["owner_id"]) != owner_id
                    or int(lr["fencing_token"]) != int(fencing_token)
                    or float(lr["lease_expires_at"]) <= now
                ):
                    self.conn.execute("ROLLBACK")
                    return False
                cur = self.conn.execute(
                    "INSERT OR IGNORE INTO lease_fenced_events(tenant_id, asset_id, window_id, fencing_token, owner_id, recorded_at) VALUES(?,?,?,?,?,?)",
                    (tenant_id, asset_id, window_id, int(fencing_token), owner_id, now),
                )
                if cur.rowcount == 0:
                    self.conn.execute("ROLLBACK")
                    return False
                self.conn.execute(
                    "UPDATE asset_leases SET watermark_time_s=MAX(watermark_time_s, ?), updated_at=? WHERE tenant_id=? AND asset_id=? AND owner_id=? AND fencing_token=?",
                    (float(watermark_time_s), now, tenant_id, asset_id, owner_id, int(fencing_token)),
                )
                self.conn.execute("COMMIT")
                return True
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def persist_fenced_diagnostic(
        self, *, tenant_id: str, asset_id: str, window_id: str, owner_id: str,
        fencing_token: int, watermark_time_s: float, expected_pending_count: int, record: dict[str, Any],
        attribution: dict[str, Any] | None, asset_status: str, alert_severity: str,
        alert_reason: str, alert_message: str, actor_id: str,
    ) -> tuple[dict[str, Any], dict[str, Any] | None] | None:
        """Apply fence, diagnostic, status, alert/audit and stream acknowledgement atomically."""
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                now = time.time()
                lr = self.conn.execute(
                    "SELECT owner_id, fencing_token, lease_expires_at FROM asset_leases WHERE tenant_id=? AND asset_id=?",
                    (tenant_id, asset_id),
                ).fetchone()
                if not lr or lr[0] != owner_id or int(lr[1]) != fencing_token or float(lr[2]) <= now:
                    self.conn.execute("ROLLBACK")
                    return None
                count = self.conn.execute(
                    "SELECT COUNT(*) FROM pending_stream_events WHERE tenant_id=? AND asset_id=? AND device_time_s<=?",
                    (tenant_id, asset_id, watermark_time_s),
                ).fetchone()[0]
                if int(count) != expected_pending_count:
                    self.conn.execute("ROLLBACK")
                    return None
                inserted = self.conn.execute(
                    "INSERT OR IGNORE INTO lease_fenced_events VALUES(?,?,?,?,?,?)",
                    (tenant_id, asset_id, window_id, fencing_token, owner_id, now),
                ).rowcount
                if not inserted:
                    self.conn.execute("ROLLBACK")
                    return None
                saved = self.save_diagnostic(tenant_id=tenant_id, asset_id=asset_id, record=record, attribution=attribution)
                self.update_asset_status(tenant_id, asset_id, asset_status)
                alert = None
                if alert_severity:
                    alert = self.create_alert(tenant_id, asset_id, alert_severity, alert_reason, alert_message)
                    self.append_alert_audit(
                        tenant_id=tenant_id, alert_id=alert["alert_id"], actor_id=actor_id,
                        actor_role="system_advisory", prev_state=None, new_state="OPEN", assignee=None,
                        review_note=f"Auto-created from diagnostic {saved['diagnostic_id']} ({record['record_digest'][:12]})",
                    )
                self.conn.execute(
                    "UPDATE asset_leases SET watermark_time_s=MAX(watermark_time_s, ?), updated_at=? WHERE tenant_id=? AND asset_id=?",
                    (watermark_time_s, now, tenant_id, asset_id),
                )
                # Once a causal cut is committed, older arrivals remain in raw telemetry but cannot reopen it.
                self.conn.execute(
                    "DELETE FROM pending_stream_events WHERE tenant_id=? AND asset_id=? AND device_time_s<=?",
                    (tenant_id, asset_id, watermark_time_s),
                )
                self.conn.execute("COMMIT")
                return saved, alert
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def allow_shared_request(self, client_key: str, max_requests: int, window_s: float) -> bool:
        """Exact sliding window, serialized across SQLite WAL connections."""
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                now = time.time()
                self.conn.execute("DELETE FROM api_rate_limits WHERE expires_at<=?", (now,))
                row = self.conn.execute("SELECT hits_json FROM api_rate_limits WHERE client_key=?", (client_key,)).fetchone()
                hits = [float(t) for t in json.loads(row[0]) if float(t) > now - window_s] if row else []
                allowed = len(hits) < max_requests
                if allowed:
                    hits.append(now)
                    self.conn.execute(
                        "INSERT INTO api_rate_limits VALUES(?,?,?) ON CONFLICT(client_key) DO UPDATE SET hits_json=excluded.hits_json,expires_at=excluded.expires_at",
                        (client_key, json.dumps(hits), now + window_s),
                    )
                self.conn.execute("COMMIT")
                return allowed
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    # ── Incident Command Center isolated demo sessions (MX-H01, MX-H05) ──────────
    def create_demo_session(self, *, session_id: str, tenant_id: str, asset_id: str, title: str, created_by: str) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            self.conn.execute(
                "INSERT INTO demo_sessions(session_id, tenant_id, asset_id, title, created_by, status, active_step, reset_count, created_at, updated_at) VALUES(?,?,?,?,?,'CREATED','baseline',0,?,?)",
                (session_id, tenant_id, asset_id, title, created_by, now, now),
            )
            row = self.conn.execute("SELECT * FROM demo_sessions WHERE tenant_id=? AND session_id=?", (tenant_id, session_id)).fetchone()
        return dict(row) if row else {}

    def get_demo_session(self, tenant_id: str, session_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self.conn.execute("SELECT * FROM demo_sessions WHERE tenant_id=? AND session_id=?", (tenant_id, session_id)).fetchone()
        return dict(row) if row else None

    def list_demo_sessions(self, tenant_id: str, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute("SELECT * FROM demo_sessions WHERE tenant_id=? ORDER BY updated_at DESC LIMIT ?", (tenant_id, limit)).fetchall()
        return [dict(r) for r in rows]

    def update_demo_session_state(self, tenant_id: str, session_id: str, *, status: str, active_step: str) -> bool:
        now = time.time()
        with self._lock:
            cur = self.conn.execute("UPDATE demo_sessions SET status=?, active_step=?, updated_at=? WHERE tenant_id=? AND session_id=?", (status, active_step, now, tenant_id, session_id))
        return cur.rowcount > 0

    def save_demo_session_run(
        self,
        *,
        run_id: str,
        session_id: str,
        tenant_id: str,
        asset_id: str,
        scenario_id: str,
        seed: int,
        severity: float,
        provenance_label: str,
        synthetic_or_demo: bool,
        diagnostic_id: str | None,
        alert_id: str | None,
        record_digest: str | None,
        model_id: str | None,
        registry_generation: int | None,
        summary: dict[str, Any],
    ) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            self.conn.execute(
                """INSERT INTO demo_session_runs(
                    run_id, session_id, tenant_id, asset_id, scenario_id, seed, severity,
                    provenance_label, synthetic_or_demo, diagnostic_id, alert_id, record_digest,
                    model_id, registry_generation, summary_json, created_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (run_id, session_id, tenant_id, asset_id, scenario_id, seed, severity, provenance_label, int(synthetic_or_demo), diagnostic_id, alert_id, record_digest, model_id, registry_generation, json.dumps(summary, sort_keys=True), now),
            )
            row = self.conn.execute("SELECT * FROM demo_session_runs WHERE tenant_id=? AND run_id=?", (tenant_id, run_id)).fetchone()
        if not row:
            return {}
        d = dict(row)
        d["synthetic_or_demo"] = bool(d["synthetic_or_demo"])
        d["summary"] = json.loads(d.pop("summary_json"))
        return d

    def list_demo_session_runs(self, tenant_id: str, session_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.conn.execute("SELECT * FROM demo_session_runs WHERE tenant_id=? AND session_id=? ORDER BY created_at ASC", (tenant_id, session_id)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["synthetic_or_demo"] = bool(d["synthetic_or_demo"])
            d["summary"] = json.loads(d.pop("summary_json"))
            out.append(d)
        return out

    def reset_demo_session(self, tenant_id: str, session_id: str) -> dict[str, Any] | None:
        now = time.time()
        with self._lock:
            self.conn.execute("DELETE FROM demo_session_runs WHERE tenant_id=? AND session_id=?", (tenant_id, session_id))
            self.conn.execute("UPDATE demo_sessions SET status='CREATED', active_step='baseline', reset_count=reset_count+1, updated_at=? WHERE tenant_id=? AND session_id=?", (now, tenant_id, session_id))
            row = self.conn.execute("SELECT * FROM demo_sessions WHERE tenant_id=? AND session_id=?", (tenant_id, session_id)).fetchone()
        return dict(row) if row else None
