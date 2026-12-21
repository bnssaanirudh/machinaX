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
        self.conn = sqlite3.connect(str(self.db_path), isolation_level=None, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL;")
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
            "CREATE TABLE IF NOT EXISTS outbox_events (event_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, event_type TEXT NOT NULL, payload_json TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'PENDING', attempts INTEGER NOT NULL DEFAULT 0, next_retry_at REAL NOT NULL, last_error TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL)",
            "CREATE TABLE IF NOT EXISTS maintenance_records (record_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, asset_id TEXT NOT NULL, note TEXT NOT NULL, author TEXT NOT NULL, created_at REAL NOT NULL)",
        ]
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                for s in stmts:
                    self.conn.execute(s)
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

    def insert_telemetry_idempotent(self, env: TelemetryEnvelopeV2) -> bool:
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
                self.conn.execute("COMMIT")
                return inserted
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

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

    def update_alert(self, tenant_id: str, alert_id: str, *, state: str | None = None, assignee: str | None = None, review_note: str | None = None) -> dict[str, Any] | None:
        with self._lock:
            cur = self.conn.execute("SELECT * FROM alerts WHERE tenant_id=? AND alert_id=?", (tenant_id, alert_id)).fetchone()
            if not cur:
                return None
            new_state = state or cur["state"]
            new_assignee = cur["assignee"] if assignee is None else assignee
            new_note = cur["review_note"] if review_note is None else review_note
            self.conn.execute(
                "UPDATE alerts SET state=?, assignee=?, review_note=?, updated_at=? WHERE tenant_id=? AND alert_id=?",
                (new_state, new_assignee, new_note, time.time(), tenant_id, alert_id),
            )
            row = self.conn.execute("SELECT * FROM alerts WHERE tenant_id=? AND alert_id=?", (tenant_id, alert_id)).fetchone()
        return dict(row) if row else None

    def backup_to(self, dest_path: Path) -> None:
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dst = sqlite3.connect(str(dest_path))
        with self._lock:
            self.conn.backup(dst)
        dst.close()
