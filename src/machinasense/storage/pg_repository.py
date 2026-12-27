"""Production PostgreSQL / TimescaleDB repository using psycopg v3 (C131, C132, C134).

Uses parameterized queries exclusively, enforces tenant_id scoping on every query/mutation,
and keeps SQLite compatibility via ``PlatformRepository`` in ``repository.py``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from machinasense.schemas_v2 import TelemetryEnvelopeV2


def load_postgres_migrations(migrations_dir: Path | str = "migrations/postgres") -> list[tuple[int, str, str]]:
    """Return ordered list of ``(version, filename, sql_text)`` migration specs."""
    root = Path(migrations_dir)
    if not root.is_dir():
        return []
    out: list[tuple[int, str, str]] = []
    for p in sorted(root.glob("*.sql")):
        prefix = p.stem.split("_", 1)[0]
        ver = int(prefix) if prefix.isdigit() else 0
        out.append((ver, p.name, p.read_text(encoding="utf-8")))
    return sorted(out, key=lambda item: (item[0], item[1]))


class PostgresPlatformRepository:
    """Parameterized psycopg v3 repository mirroring the SQLite ``PlatformRepository`` API."""

    def __init__(self, dsn: str | None = None, *, conn: Any | None = None) -> None:
        self.dsn = dsn or os.environ.get("MACHINASENSE_DATABASE_URL", "")
        self._conn = conn
        if self._conn is None and not self.dsn:
            raise ValueError("Provide dsn, MACHINASENSE_DATABASE_URL, or an injected psycopg connection")

    def _get_conn(self) -> Any:
        if self._conn is not None:
            return self._conn
        import psycopg

        self._conn = psycopg.connect(self.dsn, autocommit=False)
        return self._conn

    def apply_migrations(self, migrations_dir: Path | str = "migrations/postgres") -> list[str]:
        """Apply ordered PostgreSQL/TimescaleDB migrations transactionally."""
        migs = load_postgres_migrations(migrations_dir)
        conn = self._get_conn()
        applied: list[str] = []
        with conn.cursor() as cur:
            for _ver, name, sql in migs:
                cur.execute(sql)
                applied.append(name)
        conn.commit()
        return applied

    def create_org(self, tenant_id: str, name: str) -> dict[str, Any]:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO organizations(tenant_id, name, active) VALUES (%s, %s, TRUE) ON CONFLICT (tenant_id) DO NOTHING",
                (tenant_id, name),
            )
            cur.execute("SELECT tenant_id, name, active FROM organizations WHERE tenant_id = %s", (tenant_id,))
            row = cur.fetchone()
        conn.commit()
        return {"tenant_id": str(row[0]), "name": str(row[1]), "active": bool(row[2])} if row else {"tenant_id": tenant_id, "name": name, "active": True}

    def list_assets(self, tenant_id: str) -> list[dict[str, Any]]:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT tenant_id, asset_id, asset_type, display_name, location, status FROM assets WHERE tenant_id = %s ORDER BY asset_id",
                (tenant_id,),
            )
            cols = [d[0] for d in (cur.description or ())]
            return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]

    def insert_telemetry_idempotent(self, env: TelemetryEnvelopeV2, *, stream_pending: bool = False) -> bool:
        """Claim the stable event key and insert telemetry/outbox/pending stream atomically."""
        if self.dsn:
            import psycopg
            with psycopg.connect(self.dsn) as connection:
                isolated = PostgresPlatformRepository(conn=connection)
                isolated.dsn = ""
                return isolated.insert_telemetry_idempotent(env, stream_pending=stream_pending)
        conn = self._get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO outbox_events(event_id, tenant_id, event_type, payload_json, status, attempts)
                       VALUES (%s, %s, %s, %s::jsonb, 'PENDING', 0)
                       ON CONFLICT (event_id) DO NOTHING""",
                    (env.event_key(), env.tenant_id, "telemetry.ingested", env.model_dump_json()),
                )
                if not cur.rowcount:
                    conn.commit()
                    return False
                cur.execute(
                    """INSERT INTO telemetry_points
                       (tenant_id, asset_id, sensor_id, sequence, device_time_s, ingest_time, unit, value, source_protocol, acquisition_type, quality_flags_json)
                       VALUES (%s, %s, %s, %s, %s, to_timestamp(%s), %s, %s, %s, %s, %s::jsonb)
                       ON CONFLICT DO NOTHING""",
                    (env.tenant_id, env.asset_id, env.sensor_id, env.sequence, env.device_time_s,
                     env.ingest_time_s, env.unit, env.value, env.source_protocol, env.acquisition_type,
                     json.dumps(list(env.quality_flags))),
                )
                if not cur.rowcount:
                    conn.rollback()
                    return False
                if stream_pending:
                    cur.execute("SELECT asset_id FROM assets WHERE tenant_id=%s AND asset_id=%s FOR UPDATE", (env.tenant_id, env.asset_id))
                    cur.fetchone()
                    cur.execute("SELECT watermark_time_s FROM asset_leases WHERE tenant_id=%s AND asset_id=%s", (env.tenant_id, env.asset_id))
                    lease = cur.fetchone()
                    if lease and float(lease[0]) > 0 and env.device_time_s <= float(lease[0]):
                        stream_pending = False
                if stream_pending:
                    cur.execute(
                        "INSERT INTO pending_stream_events VALUES (%s,%s,%s,%s,%s,%s::jsonb)",
                        (env.tenant_id, env.asset_id, env.sensor_id, env.sequence, env.device_time_s, env.model_dump_json()),
                    )
            conn.commit()
            return True
        except Exception:
            conn.rollback()
            raise

    def pending_stream_events(self, tenant_id: str, asset_id: str, limit_per_channel: int) -> tuple[list[TelemetryEnvelopeV2], int]:
        if self.dsn:
            import psycopg
            with psycopg.connect(self.dsn) as connection:
                isolated = PostgresPlatformRepository(conn=connection)
                isolated.dsn = ""
                return isolated.pending_stream_events(tenant_id, asset_id, limit_per_channel)
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """SELECT payload_json, total FROM (
                       SELECT payload_json, COUNT(*) OVER () AS total, ROW_NUMBER() OVER (
                           PARTITION BY sensor_id ORDER BY device_time_s DESC, sequence DESC
                       ) AS rn FROM pending_stream_events WHERE tenant_id=%s AND asset_id=%s
                   ) AS ranked WHERE rn<=%s""",
                (tenant_id, asset_id, limit_per_channel),
            )
            rows = cur.fetchall()
        conn.commit()
        return [TelemetryEnvelopeV2.model_validate(r[0] if isinstance(r[0], dict) else json.loads(r[0])) for r in rows], int(rows[0][1]) if rows else 0

    def get_asset_watermark(self, tenant_id: str, asset_id: str) -> float | None:
        if self.dsn:
            import psycopg
            with psycopg.connect(self.dsn) as connection:
                isolated = PostgresPlatformRepository(conn=connection)
                isolated.dsn = ""
                return isolated.get_asset_watermark(tenant_id, asset_id)
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute("SELECT watermark_time_s FROM asset_leases WHERE tenant_id=%s AND asset_id=%s", (tenant_id, asset_id))
            row = cur.fetchone()
        conn.commit()
        return float(row[0]) if row else None

    def claim_outbox_pending(self, *, now_epoch_s: float, limit: int = 50) -> list[dict[str, Any]]:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """SELECT event_id, attempts, payload_json
                   FROM outbox_events
                   WHERE status = 'PENDING' AND next_retry_at <= to_timestamp(%s)
                   ORDER BY created_at ASC
                   LIMIT %s
                   FOR UPDATE SKIP LOCKED""",
                (now_epoch_s, limit),
            )
            rows = cur.fetchall()
        conn.commit()
        out: list[dict[str, Any]] = []
        for ev_id, attempts, raw_payload in rows:
            payload = raw_payload if isinstance(raw_payload, dict) else json.loads(raw_payload)
            out.append({"event_id": str(ev_id), "attempts": int(attempts), "payload": payload})
        return out

    def mark_outbox_delivered(self, event_id: str, attempts: int) -> None:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE outbox_events SET status = 'DELIVERED', attempts = %s, last_error = '' WHERE event_id = %s",
                (attempts, event_id),
            )
        conn.commit()

    def mark_outbox_retry(self, event_id: str, attempts: int, next_retry_epoch_s: float, error_msg: str) -> None:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE outbox_events SET attempts = %s, next_retry_at = to_timestamp(%s), last_error = %s WHERE event_id = %s",
                (attempts, next_retry_epoch_s, error_msg, event_id),
            )
        conn.commit()

    def mark_outbox_dead_letter(self, event_id: str, attempts: int, error_msg: str) -> None:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE outbox_events SET status = 'DEAD_LETTER', attempts = %s, last_error = %s WHERE event_id = %s",
                (attempts, error_msg, event_id),
            )
        conn.commit()

    def outbox_counts(self) -> dict[str, int]:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute("SELECT status, COUNT(*) FROM outbox_events GROUP BY status")
            rows = cur.fetchall()
        out = {"PENDING": 0, "DELIVERED": 0, "DEAD_LETTER": 0}
        for st, cnt in rows:
            out[str(st)] = int(cnt)
        return out

    def query_1m_summary(self, tenant_id: str, asset_id: str, *, limit: int = 120) -> list[dict[str, Any]]:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """SELECT tenant_id, asset_id, sensor_id, bucket_min, n_samples, mean_val, min_val, max_val, n_missing
                   FROM telemetry_1m_summary
                   WHERE tenant_id = %s AND asset_id = %s
                   ORDER BY bucket_min DESC LIMIT %s""",
                (tenant_id, asset_id, limit),
            )
            cols = [d[0] for d in (cur.description or ())]
            return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]

    @staticmethod
    def pg_dump_command(out_file: str = "backup.dump", *, dsn: str | None = None, db_url_env: str = "MACHINASENSE_DATABASE_URL") -> list[str]:
        """Build safe argv list for subprocess.run(..., shell=False) expanding env var safely (no literal $VAR)."""
        resolved = dsn if dsn is not None else os.environ.get(db_url_env, "")
        if not resolved:
            raise ValueError(f"Missing PostgreSQL DSN (env {db_url_env} unset)")
        return ["pg_dump", "--format=custom", f"--dbname={resolved}", f"--file={out_file}"]

    @staticmethod
    def pg_restore_command(
        dump_file: str = "backup.dump",
        *,
        dsn: str | None = None,
        db_url_env: str = "MACHINASENSE_DATABASE_URL",
        clean: bool = True,
    ) -> list[str]:
        """Build safe argv list for subprocess.run(..., shell=False) expanding env var safely (no literal $VAR).

        Set ``clean=False`` when restoring into a freshly created TimescaleDB database wrapped by
        ``timescaledb_pre_restore()`` / ``timescaledb_post_restore()``.
        """
        resolved = dsn if dsn is not None else os.environ.get(db_url_env, "")
        if not resolved:
            raise ValueError(f"Missing PostgreSQL DSN (env {db_url_env} unset)")
        args = ["pg_restore"]
        if clean:
            args.extend(["--clean", "--if-exists"])
        args.extend([f"--dbname={resolved}", dump_file])
        return args

    @staticmethod
    def select_backend(*, environment: str = "local", db_path: Path | str = "artifacts/platform.db", dsn: str | None = None) -> tuple[str, Any]:
        """Explicit backend factory: production MUST have PostgreSQL DSN (fails closed)."""
        from machinasense.storage.repository import PlatformRepository

        resolved_dsn = dsn or os.environ.get("MACHINASENSE_DATABASE_URL", "")
        if environment.lower() == "production":
            if not resolved_dsn:
                raise RuntimeError("Production environment requires MACHINASENSE_DATABASE_URL (refusing SQLite fallback)")
            return "postgres", PostgresPlatformRepository(dsn=resolved_dsn)
        if resolved_dsn.startswith(("postgres://", "postgresql://")):
            return "postgres", PostgresPlatformRepository(dsn=resolved_dsn)
        return "sqlite", PlatformRepository(db_path)

    def create_user(self, tenant_id: str, username: str, password: str, role: str) -> dict[str, Any]:
        import uuid

        from machinasense.serving.auth import hash_password

        uid = f"usr_{uuid.uuid4().hex[:12]}"
        pw_hash = hash_password(password)
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO users(user_id, tenant_id, username, role, password_hash, active) VALUES (%s, %s, %s, %s, %s, TRUE)",
                (uid, tenant_id, username, role, pw_hash),
            )
        conn.commit()
        return {"user_id": uid, "tenant_id": tenant_id, "username": username, "role": role, "active": True}

    def get_user_by_username(self, tenant_id: str, username: str) -> dict[str, Any] | None:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT user_id, tenant_id, username, role, password_hash, active FROM users WHERE tenant_id = %s AND username = %s AND active = TRUE",
                (tenant_id, username),
            )
            row = cur.fetchone()
            if not row:
                return None
            cols = [d[0] for d in (cur.description or ())]
            return dict(zip(cols, row, strict=True))

    def list_orgs(self, *, tenant_id: str, is_global_admin: bool = False) -> list[dict[str, Any]]:
        conn = self._get_conn()
        with conn.cursor() as cur:
            if is_global_admin:
                cur.execute("SELECT tenant_id, name, active FROM organizations ORDER BY tenant_id")
            else:
                cur.execute("SELECT tenant_id, name, active FROM organizations WHERE tenant_id = %s", (tenant_id,))
            cols = [d[0] for d in (cur.description or ())]
            return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]

    def list_users(self, tenant_id: str) -> list[dict[str, Any]]:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute("SELECT user_id, tenant_id, username, role, active FROM users WHERE tenant_id = %s ORDER BY username", (tenant_id,))
            cols = [d[0] for d in (cur.description or ())]
            return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]

    def upsert_asset(self, tenant_id: str, asset_id: str, asset_type: str, display_name: str, *, location: str = "", status: str = "NORMAL", metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        conn = self._get_conn()
        mj = json.dumps(metadata or {}, sort_keys=True)
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO assets(tenant_id, asset_id, asset_type, display_name, location, status, metadata_json)
                   VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
                   ON CONFLICT (tenant_id, asset_id) DO UPDATE SET display_name = EXCLUDED.display_name, location = EXCLUDED.location, status = EXCLUDED.status, metadata_json = EXCLUDED.metadata_json""",
                (tenant_id, asset_id, asset_type, display_name, location, status, mj),
            )
        conn.commit()
        return {"tenant_id": tenant_id, "asset_id": asset_id, "asset_type": asset_type, "display_name": display_name, "location": location, "status": status, "metadata": metadata or {}}

    def get_asset(self, tenant_id: str, asset_id: str) -> dict[str, Any] | None:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute("SELECT tenant_id, asset_id, asset_type, display_name, location, status, metadata_json FROM assets WHERE tenant_id = %s AND asset_id = %s", (tenant_id, asset_id))
            row = cur.fetchone()
            if not row:
                return None
            cols = [d[0] for d in (cur.description or ())]
            d = dict(zip(cols, row, strict=True))
            d["metadata"] = d.pop("metadata_json") if isinstance(d.get("metadata_json"), dict) else json.loads(d.pop("metadata_json") or "{}")
            return d

    def register_device(self, tenant_id: str, device_id: str, asset_id: str, protocol: str) -> dict[str, Any]:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO devices(tenant_id, device_id, asset_id, protocol, read_only, enabled) VALUES (%s, %s, %s, %s, TRUE, TRUE) ON CONFLICT (tenant_id, device_id) DO UPDATE SET protocol = EXCLUDED.protocol, enabled = TRUE",
                (tenant_id, device_id, asset_id, protocol),
            )
        conn.commit()
        return {"tenant_id": tenant_id, "device_id": device_id, "asset_id": asset_id, "protocol": protocol, "read_only": True, "enabled": True}

    def list_devices(self, tenant_id: str) -> list[dict[str, Any]]:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute("SELECT tenant_id, device_id, asset_id, protocol, read_only, enabled FROM devices WHERE tenant_id = %s ORDER BY device_id", (tenant_id,))
            cols = [d[0] for d in (cur.description or ())]
            return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]

    def query_telemetry(self, tenant_id: str, asset_id: str, *, sensor_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        conn = self._get_conn()
        with conn.cursor() as cur:
            if sensor_id:
                cur.execute(
                    "SELECT tenant_id, asset_id, sensor_id, sequence, device_time_s, unit, value, source_protocol, acquisition_type, quality_flags_json FROM telemetry_points WHERE tenant_id = %s AND asset_id = %s AND sensor_id = %s ORDER BY device_time_s DESC LIMIT %s",
                    (tenant_id, asset_id, sensor_id, limit),
                )
            else:
                cur.execute(
                    "SELECT tenant_id, asset_id, sensor_id, sequence, device_time_s, unit, value, source_protocol, acquisition_type, quality_flags_json FROM telemetry_points WHERE tenant_id = %s AND asset_id = %s ORDER BY device_time_s DESC LIMIT %s",
                    (tenant_id, asset_id, limit),
                )
            cols = [d[0] for d in (cur.description or ())]
            out = []
            for row in cur.fetchall():
                d = dict(zip(cols, row, strict=True))
                qf = d.pop("quality_flags_json")
                d["quality_flags"] = qf if isinstance(qf, list) else json.loads(qf or "[]")
                out.append(d)
            return out

    def update_asset_status(self, tenant_id: str, asset_id: str, status: str, _commit: bool = True) -> bool:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute("UPDATE assets SET status = %s WHERE tenant_id = %s AND asset_id = %s", (status, tenant_id, asset_id))
            updated = cur.rowcount > 0
        if _commit:
            conn.commit()
        return updated

    def save_diagnostic(
        self,
        *,
        tenant_id: str,
        asset_id: str,
        record: dict[str, Any],
        attribution: dict[str, Any] | None = None,
        _commit: bool = True,
    ) -> dict[str, Any]:
        import uuid

        did = f"diag_{uuid.uuid4().hex[:12]}"
        q = record.get("quality", {})
        acq = str(record.get("provenance", {}).get("acquisition_type", "real_lab_rig"))
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO diagnostics(
                    diagnostic_id, tenant_id, asset_id, sample_id, dataset_id, acquisition_type,
                    observed_until, model_id, model_hash, preprocessing_hash, calibration_hash,
                    policy_version, abstain, mean_valid_fraction, joint_min_confidence,
                    record_digest, record_json, attribution_json
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb)""",
                (
                    did, tenant_id, asset_id,
                    str(record.get("sample_id", "")), str(record.get("dataset_id", "")), acq,
                    float(record.get("observed_until", 0.0)), str(record.get("model_id", "")),
                    str(record.get("model_hash", "")), str(record.get("preprocessing_hash", "")),
                    str(record.get("calibration_hash", "")), str(record.get("policy_version", "")),
                    bool(record.get("abstain")), float(q.get("mean_valid_fraction", 0.0)),
                    float(q.get("joint_min_confidence", 0.0)), str(record.get("record_digest", "")),
                    json.dumps(record, sort_keys=True),
                    json.dumps(attribution, sort_keys=True) if attribution is not None else None,
                ),
            )
        if _commit:
            conn.commit()
        return {"diagnostic_id": did, "tenant_id": tenant_id, "asset_id": asset_id, "acquisition_type": acq, "record": record, "attribution": attribution}

    def list_diagnostics(self, tenant_id: str, *, asset_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        conn = self._get_conn()
        with conn.cursor() as cur:
            if asset_id:
                cur.execute(
                    "SELECT diagnostic_id, tenant_id, asset_id, acquisition_type, EXTRACT(EPOCH FROM created_at), record_json, attribution_json FROM diagnostics WHERE tenant_id = %s AND asset_id = %s ORDER BY created_at DESC LIMIT %s",
                    (tenant_id, asset_id, limit),
                )
            else:
                cur.execute(
                    "SELECT diagnostic_id, tenant_id, asset_id, acquisition_type, EXTRACT(EPOCH FROM created_at), record_json, attribution_json FROM diagnostics WHERE tenant_id = %s ORDER BY created_at DESC LIMIT %s",
                    (tenant_id, limit),
                )
            rows = cur.fetchall()
        out = []
        for did, tid, aid, acq, ts, rj, aj in rows:
            out.append({
                "diagnostic_id": str(did), "tenant_id": str(tid), "asset_id": str(aid),
                "acquisition_type": str(acq), "created_at": float(ts),
                "record": rj if isinstance(rj, dict) else json.loads(rj),
                "attribution": (aj if isinstance(aj, dict) else json.loads(aj)) if aj is not None else None,
            })
        return out

    def get_diagnostic(self, tenant_id: str, diagnostic_id: str) -> dict[str, Any] | None:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT diagnostic_id, tenant_id, asset_id, acquisition_type, EXTRACT(EPOCH FROM created_at), record_json, attribution_json FROM diagnostics WHERE tenant_id = %s AND diagnostic_id = %s",
                (tenant_id, diagnostic_id),
            )
            r = cur.fetchone()
        if not r:
            return None
        did, tid, aid, acq, ts, rj, aj = r
        return {
            "diagnostic_id": str(did), "tenant_id": str(tid), "asset_id": str(aid),
            "acquisition_type": str(acq), "created_at": float(ts),
            "record": rj if isinstance(rj, dict) else json.loads(rj),
            "attribution": (aj if isinstance(aj, dict) else json.loads(aj)) if aj is not None else None,
        }

    def append_alert_audit(self, *, tenant_id: str, alert_id: str, actor_id: str, actor_role: str, prev_state: str | None, new_state: str, assignee: str | None, review_note: str, _commit: bool = True) -> dict[str, Any]:
        import uuid

        aud_id = f"aud_{uuid.uuid4().hex[:12]}"
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO alert_audit_log(audit_id, tenant_id, alert_id, actor_id, actor_role, prev_state, new_state, assignee, review_note) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (aud_id, tenant_id, alert_id, actor_id, actor_role, prev_state, new_state, assignee, review_note),
            )
        if _commit:
            conn.commit()
        return {"audit_id": aud_id, "alert_id": alert_id, "actor_id": actor_id, "prev_state": prev_state, "new_state": new_state}

    def list_alert_history(self, tenant_id: str, alert_id: str) -> list[dict[str, Any]]:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT audit_id, tenant_id, alert_id, actor_id, actor_role, prev_state, new_state, assignee, review_note, EXTRACT(EPOCH FROM created_at) AS created_at FROM alert_audit_log WHERE tenant_id = %s AND alert_id = %s ORDER BY created_at ASC",
                (tenant_id, alert_id),
            )
            cols = [d[0] for d in (cur.description or ())]
            return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]

    def create_alert(self, tenant_id: str, asset_id: str, severity: str, reason_code: str, message: str, _commit: bool = True) -> dict[str, Any]:
        import uuid

        aid = f"alt_{uuid.uuid4().hex[:12]}"
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO alerts(alert_id, tenant_id, asset_id, severity, state, reason_code, message, advisory_only) VALUES (%s, %s, %s, %s, 'OPEN', %s, %s, TRUE)",
                (aid, tenant_id, asset_id, severity, reason_code, message),
            )
        if _commit:
            conn.commit()
        return {"alert_id": aid, "tenant_id": tenant_id, "asset_id": asset_id, "severity": severity, "state": "OPEN", "reason_code": reason_code, "message": message, "assignee": None, "review_note": "", "advisory_only": True}

    def list_alerts(self, tenant_id: str, *, state: str | None = None) -> list[dict[str, Any]]:
        conn = self._get_conn()
        with conn.cursor() as cur:
            if state:
                cur.execute("SELECT alert_id, tenant_id, asset_id, severity, state, reason_code, message, assignee, review_note, advisory_only FROM alerts WHERE tenant_id = %s AND state = %s ORDER BY created_at DESC", (tenant_id, state))
            else:
                cur.execute("SELECT alert_id, tenant_id, asset_id, severity, state, reason_code, message, assignee, review_note, advisory_only FROM alerts WHERE tenant_id = %s ORDER BY created_at DESC", (tenant_id,))
            cols = [d[0] for d in (cur.description or ())]
            return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]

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
        import uuid

        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute("SELECT alert_id, tenant_id, asset_id, severity, state, reason_code, message, assignee, review_note, advisory_only FROM alerts WHERE tenant_id = %s AND alert_id = %s", (tenant_id, alert_id))
            row = cur.fetchone()
            if not row:
                return None
            cols = [d[0] for d in (cur.description or ())]
            cur_d = dict(zip(cols, row, strict=True))
            prev_state = str(cur_d["state"])
            ns = state or prev_state
            na = cur_d["assignee"] if assignee is None else assignee
            nn = cur_d["review_note"] if review_note is None else review_note
            cur.execute("UPDATE alerts SET state = %s, assignee = %s, review_note = %s, updated_at = NOW() WHERE tenant_id = %s AND alert_id = %s", (ns, na, nn, tenant_id, alert_id))
            cur.execute(
                "INSERT INTO alert_audit_log(audit_id, tenant_id, alert_id, actor_id, actor_role, prev_state, new_state, assignee, review_note) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (f"aud_{uuid.uuid4().hex[:12]}", tenant_id, alert_id, actor_id, actor_role, prev_state, ns, na, nn),
            )
        conn.commit()
        cur_d.update({"state": ns, "assignee": na, "review_note": nn})
        return cur_d

    def ping(self) -> bool:
        try:
            conn = self._get_conn()
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                row = cur.fetchone()
            return bool(row and row[0] == 1)
        except Exception:
            return False

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    # --- Phase XVII (C161, C166, C167): Persistent JWT revocation, governance, feedback & lab runs ---

    def revoke_jti(self, jti: str, expires_at_s: float) -> None:
        import time as _time

        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO revoked_tokens(jti, expires_at_s) VALUES (%s, %s) ON CONFLICT (jti) DO UPDATE SET expires_at_s = EXCLUDED.expires_at_s",
                (jti, float(expires_at_s)),
            )
            cur.execute("DELETE FROM revoked_tokens WHERE expires_at_s < %s", (_time.time() - 60.0,))
        conn.commit()

    def is_jti_revoked(self, jti: str) -> bool:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM revoked_tokens WHERE jti = %s", (jti,))
            return cur.fetchone() is not None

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
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO governance_models(model_id, split_hash, state, metrics_json, approvals_json, notes, updated_at)
                   VALUES (%s, %s, %s, %s::jsonb, %s::jsonb, %s, NOW())
                   ON CONFLICT (model_id) DO UPDATE SET
                     split_hash = EXCLUDED.split_hash, state = EXCLUDED.state,
                     metrics_json = EXCLUDED.metrics_json, approvals_json = EXCLUDED.approvals_json,
                     notes = EXCLUDED.notes, updated_at = NOW()""",
                (model_id, split_hash, state, json.dumps(metrics, sort_keys=True), json.dumps(approvals, sort_keys=True), notes),
            )
        conn.commit()

    def list_governance_models(self) -> list[dict[str, Any]]:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT model_id, split_hash, state, metrics_json, approvals_json, notes, EXTRACT(EPOCH FROM updated_at) FROM governance_models ORDER BY model_id"
            )
            rows = cur.fetchall()
        return [
            {
                "model_id": str(r[0]),
                "dataset_version_hash": str(r[1]),
                "state": str(r[2]),
                "metrics_summary": r[3] if isinstance(r[3], dict) else json.loads(r[3]),
                "approvals": r[4] if isinstance(r[4], list) else json.loads(r[4]),
                "notes": str(r[5]),
                "updated_at": float(r[6]),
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
        import uuid

        fid = f"fb_{uuid.uuid4().hex[:12]}"
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO operator_feedback(feedback_id, tenant_id, diagnostic_id, actor_id, actor_role, verdict, note) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (fid, tenant_id, diagnostic_id, actor_id, actor_role, verdict, note),
            )
        conn.commit()
        return {
            "feedback_id": fid,
            "tenant_id": tenant_id,
            "diagnostic_id": diagnostic_id,
            "actor_id": actor_id,
            "actor_role": actor_role,
            "verdict": verdict,
            "note": note,
            "mutates_frozen_evidence": False,
            "triggers_auto_retrain": False,
        }

    def list_operator_feedback(self, tenant_id: str, diagnostic_id: str) -> list[dict[str, Any]]:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT feedback_id, tenant_id, diagnostic_id, actor_id, actor_role, verdict, note, EXTRACT(EPOCH FROM created_at) AS created_at FROM operator_feedback WHERE tenant_id = %s AND diagnostic_id = %s ORDER BY created_at DESC",
                (tenant_id, diagnostic_id),
            )
            cols = [d[0] for d in (cur.description or ())]
            return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]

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
        import uuid

        rid = f"rel_{uuid.uuid4().hex[:12]}"
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO reliability_experiments(run_id, tenant_id, asset_id, actor_id, fault_mode, seed, n_samples, summary_json, record_digest) VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)",
                (rid, tenant_id, asset_id, actor_id, fault_mode, int(seed), int(n_samples), json.dumps(summary, sort_keys=True), record_digest),
            )
        conn.commit()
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
        }

    def list_reliability_experiments(self, tenant_id: str, *, limit: int = 30) -> list[dict[str, Any]]:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT run_id, tenant_id, asset_id, actor_id, fault_mode, seed, n_samples, summary_json, record_digest, EXTRACT(EPOCH FROM created_at) FROM reliability_experiments WHERE tenant_id = %s ORDER BY created_at DESC LIMIT %s",
                (tenant_id, limit),
            )
            rows = cur.fetchall()
        return [
            {
                "run_id": str(r[0]),
                "tenant_id": str(r[1]),
                "asset_id": r[2],
                "actor_id": str(r[3]),
                "fault_mode": str(r[4]),
                "seed": int(r[5]),
                "n_samples": int(r[6]),
                "summary": r[7] if isinstance(r[7], dict) else json.loads(r[7]),
                "record_digest": str(r[8]),
                "created_at": float(r[9]),
            }
            for r in rows
        ]

    def get_reliability_experiment(self, tenant_id: str, run_id: str) -> dict[str, Any] | None:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT run_id, tenant_id, asset_id, actor_id, fault_mode, seed, n_samples, summary_json, record_digest, EXTRACT(EPOCH FROM created_at) FROM reliability_experiments WHERE tenant_id = %s AND run_id = %s",
                (tenant_id, run_id),
            )
            r = cur.fetchone()
        if not r:
            return None
        return {
            "run_id": str(r[0]),
            "tenant_id": str(r[1]),
            "asset_id": r[2],
            "actor_id": str(r[3]),
            "fault_mode": str(r[4]),
            "seed": int(r[5]),
            "n_samples": int(r[6]),
            "summary": r[7] if isinstance(r[7], dict) else json.loads(r[7]),
            "record_digest": str(r[8]),
            "created_at": float(r[9]),
        }

    # --- Phase XVIII (C175, C178, C179): Persistent digital twins, maintenance & incidents ---

    def save_digital_twin(self, *, tenant_id: str, asset_id: str, asset_type: str, active_model_id: str, state: dict[str, Any]) -> None:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO digital_twins(tenant_id, asset_id, asset_type, active_model_id, state_json, updated_at)
                   VALUES (%s,%s,%s,%s,%s::jsonb,NOW())
                   ON CONFLICT (tenant_id, asset_id) DO UPDATE SET
                     active_model_id = EXCLUDED.active_model_id, state_json = EXCLUDED.state_json, updated_at = NOW()""",
                (tenant_id, asset_id, asset_type, active_model_id, json.dumps(state, sort_keys=True)),
            )
        conn.commit()

    def get_digital_twin_state(self, tenant_id: str, asset_id: str) -> dict[str, Any] | None:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute("SELECT state_json FROM digital_twins WHERE tenant_id = %s AND asset_id = %s", (tenant_id, asset_id))
            r = cur.fetchone()
        if not r:
            return None
        return r[0] if isinstance(r[0], dict) else json.loads(r[0])

    def add_maintenance_record(self, *, tenant_id: str, asset_id: str, note: str, author: str) -> dict[str, Any]:
        import uuid

        rid = f"mnt_{uuid.uuid4().hex[:12]}"
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO maintenance_records(record_id, tenant_id, asset_id, note, author) VALUES (%s,%s,%s,%s,%s) RETURNING EXTRACT(EPOCH FROM created_at)",
                (rid, tenant_id, asset_id, note, author),
            )
            ts = float(cur.fetchone()[0])
        conn.commit()
        return {"record_id": rid, "tenant_id": tenant_id, "asset_id": asset_id, "note": note, "author": author, "created_at": ts}

    def list_maintenance_records(self, tenant_id: str, asset_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT record_id, tenant_id, asset_id, note, author, EXTRACT(EPOCH FROM created_at) AS created_at FROM maintenance_records WHERE tenant_id = %s AND asset_id = %s ORDER BY created_at DESC LIMIT %s",
                (tenant_id, asset_id, limit),
            )
            cols = [d[0] for d in (cur.description or ())]
            return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]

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
        import uuid

        iid = f"inc_{uuid.uuid4().hex[:12]}"
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO incident_reports(incident_id, tenant_id, asset_id, diagnostic_id, alert_id, severity, state, advisory_json, approved_by, record_digest) VALUES (%s,%s,%s,%s,%s,%s,'OPEN',%s::jsonb,NULL,%s) RETURNING EXTRACT(EPOCH FROM created_at)",
                (iid, tenant_id, asset_id, diagnostic_id, alert_id, severity, json.dumps(advisory, sort_keys=True), record_digest),
            )
            ts = float(cur.fetchone()[0])
        conn.commit()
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
            "created_at": ts,
        }

    def list_incidents(self, tenant_id: str, *, asset_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        conn = self._get_conn()
        with conn.cursor() as cur:
            if asset_id:
                cur.execute(
                    "SELECT incident_id, tenant_id, asset_id, diagnostic_id, alert_id, severity, state, advisory_json, approved_by, record_digest, EXTRACT(EPOCH FROM created_at) FROM incident_reports WHERE tenant_id = %s AND asset_id = %s ORDER BY created_at DESC LIMIT %s",
                    (tenant_id, asset_id, limit),
                )
            else:
                cur.execute(
                    "SELECT incident_id, tenant_id, asset_id, diagnostic_id, alert_id, severity, state, advisory_json, approved_by, record_digest, EXTRACT(EPOCH FROM created_at) FROM incident_reports WHERE tenant_id = %s ORDER BY created_at DESC LIMIT %s",
                    (tenant_id, limit),
                )
            rows = cur.fetchall()
        return [
            {
                "incident_id": str(r[0]),
                "tenant_id": str(r[1]),
                "asset_id": str(r[2]),
                "diagnostic_id": r[3],
                "alert_id": r[4],
                "severity": str(r[5]),
                "state": str(r[6]),
                "advisory": r[7] if isinstance(r[7], dict) else json.loads(r[7]),
                "approved_by": r[8],
                "record_digest": str(r[9]),
                "created_at": float(r[10]),
            }
            for r in rows
        ]

    def get_incident(self, tenant_id: str, incident_id: str) -> dict[str, Any] | None:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT incident_id, tenant_id, asset_id, diagnostic_id, alert_id, severity, state, advisory_json, approved_by, record_digest, EXTRACT(EPOCH FROM created_at) FROM incident_reports WHERE tenant_id = %s AND incident_id = %s",
                (tenant_id, incident_id),
            )
            r = cur.fetchone()
        if not r:
            return None
        return {
            "incident_id": str(r[0]),
            "tenant_id": str(r[1]),
            "asset_id": str(r[2]),
            "diagnostic_id": r[3],
            "alert_id": r[4],
            "severity": str(r[5]),
            "state": str(r[6]),
            "advisory": r[7] if isinstance(r[7], dict) else json.loads(r[7]),
            "approved_by": r[8],
            "record_digest": str(r[9]),
            "created_at": float(r[10]),
        }

    def approve_incident(self, tenant_id: str, incident_id: str, approver: str) -> dict[str, Any] | None:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE incident_reports SET state = 'REVIEWED', approved_by = %s WHERE tenant_id = %s AND incident_id = %s",
                (approver, tenant_id, incident_id),
            )
            updated = cur.rowcount > 0
        conn.commit()
        return self.get_incident(tenant_id, incident_id) if updated else None

    # --- Phase XXI (C212, C213): PostgreSQL Distributed Registry CAS & Asset Leases ---

    def get_registry_state(self, scope: str = "global") -> dict[str, Any] | None:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT scope, active_model_id, previous_model_id, generation, updated_by, EXTRACT(EPOCH FROM updated_at) FROM model_registry_state WHERE scope = %s",
                (scope,),
            )
            r = cur.fetchone()
        if not r:
            return None
        return {
            "scope": str(r[0]), "active_model_id": str(r[1]), "previous_model_id": r[2],
            "generation": int(r[3]), "updated_by": str(r[4]), "updated_at": float(r[5]),
        }

    def ensure_registry_state(self, active_model_id: str, *, scope: str = "global") -> dict[str, Any]:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO model_registry_state(scope, active_model_id, previous_model_id, generation, updated_by)
                   VALUES (%s, %s, NULL, 1, 'system') ON CONFLICT (scope) DO NOTHING""",
                (scope, active_model_id),
            )
        conn.commit()
        return self.get_registry_state(scope) or {}

    def cas_promote_model(
        self,
        *,
        to_model_id: str,
        expected_generation: int,
        actor_id: str,
        action: str = "PROMOTE",
        scope: str = "global",
    ) -> tuple[bool, dict[str, Any]]:
        import uuid

        aid = f"mgov_{uuid.uuid4().hex[:12]}"
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT active_model_id, generation FROM model_registry_state WHERE scope = %s FOR UPDATE",
                (scope,),
            )
            row = cur.fetchone()
            if row is None:
                cur.execute(
                    """INSERT INTO model_registry_state(scope, active_model_id, previous_model_id, generation, updated_by)
                       VALUES (%s, %s, NULL, 1, %s)""",
                    (scope, to_model_id, actor_id),
                )
                from_id, res_gen = None, 1
                ok = expected_generation in (0, 1)
                outcome = "APPLIED" if ok else "CONFLICT"
            else:
                from_id, cur_gen = str(row[0]), int(row[1])
                if cur_gen != expected_generation:
                    ok, res_gen, outcome = False, cur_gen, "CONFLICT"
                else:
                    res_gen = cur_gen + 1
                    cur.execute(
                        """UPDATE model_registry_state
                           SET active_model_id = %s, previous_model_id = %s, generation = %s, updated_by = %s, updated_at = NOW()
                           WHERE scope = %s AND generation = %s""",
                        (to_model_id, from_id, res_gen, actor_id, scope, expected_generation),
                    )
                    ok, outcome = True, "APPLIED"
            cur.execute(
                """INSERT INTO model_governance_audit
                   (audit_id, scope, action, actor_id, from_model_id, to_model_id, expected_generation, resulting_generation, outcome, detail)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (aid, scope, action, actor_id, from_id, to_model_id, expected_generation, res_gen, outcome, "" if ok else "generation mismatch"),
            )
        conn.commit()
        return ok, (self.get_registry_state(scope) or {})

    def list_model_governance_audit(self, scope: str = "global", limit: int = 50) -> list[dict[str, Any]]:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT audit_id, scope, action, actor_id, from_model_id, to_model_id, expected_generation, resulting_generation, outcome, detail, EXTRACT(EPOCH FROM created_at) FROM model_governance_audit WHERE scope = %s ORDER BY created_at DESC LIMIT %s",
                (scope, limit),
            )
            rows = cur.fetchall()
        return [
            {
                "audit_id": str(r[0]), "scope": str(r[1]), "action": str(r[2]), "actor_id": str(r[3]),
                "from_model_id": r[4], "to_model_id": str(r[5]), "expected_generation": r[6],
                "resulting_generation": r[7], "outcome": str(r[8]), "detail": str(r[9]), "created_at": float(r[10]),
            }
            for r in rows
        ]

    def acquire_asset_lease(
        self,
        tenant_id: str,
        asset_id: str,
        owner_id: str,
        *,
        ttl_s: float = 30.0,
    ) -> tuple[bool, dict[str, Any]]:
        if self.dsn:
            import psycopg
            with psycopg.connect(self.dsn) as connection:
                isolated = PostgresPlatformRepository(conn=connection)
                isolated.dsn = ""
                return isolated.acquire_asset_lease(tenant_id, asset_id, owner_id, ttl_s=ttl_s)
        conn = self._get_conn()
        eff_ttl = max(1.0, float(ttl_s))
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO asset_leases(tenant_id, asset_id, owner_id, lease_expires_at, watermark_time_s, fencing_token)
                   VALUES (%s, %s, %s, clock_timestamp() + (%s * INTERVAL '1 second'), 0.0, 1)
                   ON CONFLICT (tenant_id, asset_id) DO UPDATE
                   SET owner_id = EXCLUDED.owner_id,
                       lease_expires_at = EXCLUDED.lease_expires_at,
                       fencing_token = CASE WHEN asset_leases.owner_id = EXCLUDED.owner_id AND asset_leases.lease_expires_at > clock_timestamp() THEN asset_leases.fencing_token ELSE asset_leases.fencing_token + 1 END,
                       updated_at = NOW()
                   WHERE asset_leases.owner_id = EXCLUDED.owner_id OR asset_leases.lease_expires_at <= clock_timestamp()
                   RETURNING tenant_id, asset_id, owner_id, EXTRACT(EPOCH FROM lease_expires_at), watermark_time_s, fencing_token""",
                (tenant_id, asset_id, owner_id, eff_ttl),
            )
            row = cur.fetchone()
            ok = row is not None
            if not ok:
                cur.execute(
                    "SELECT tenant_id, asset_id, owner_id, EXTRACT(EPOCH FROM lease_expires_at), watermark_time_s, fencing_token FROM asset_leases WHERE tenant_id = %s AND asset_id = %s",
                    (tenant_id, asset_id),
                )
                row = cur.fetchone()
        conn.commit()
        if not row:
            return False, {}
        return ok, {
            "tenant_id": str(row[0]), "asset_id": str(row[1]), "owner_id": str(row[2]),
            "lease_expires_at": float(row[3]), "watermark_time_s": float(row[4]), "fencing_token": int(row[5]),
        }

    def commit_fenced_window(
        self,
        tenant_id: str,
        asset_id: str,
        window_id: str,
        owner_id: str,
        fencing_token: int,
        watermark_time_s: float,
    ) -> bool:
        """PostgreSQL atomic fencing check + idempotent window record + watermark advance (C222)."""
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT owner_id, fencing_token, lease_expires_at > clock_timestamp() FROM asset_leases WHERE tenant_id = %s AND asset_id = %s FOR UPDATE",
                (tenant_id, asset_id),
            )
            lr = cur.fetchone()
            if not lr or str(lr[0]) != owner_id or int(lr[1]) != int(fencing_token) or not bool(lr[2]):
                conn.rollback()
                return False
            cur.execute(
                """INSERT INTO lease_fenced_events(tenant_id, asset_id, window_id, fencing_token, owner_id)
                   VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
                (tenant_id, asset_id, window_id, int(fencing_token), owner_id),
            )
            if cur.rowcount == 0:
                conn.rollback()
                return False
            cur.execute(
                "UPDATE asset_leases SET watermark_time_s = GREATEST(watermark_time_s, %s), updated_at = NOW() WHERE tenant_id = %s AND asset_id = %s AND owner_id = %s AND fencing_token = %s",
                (float(watermark_time_s), tenant_id, asset_id, owner_id, int(fencing_token)),
            )
        conn.commit()
        return True

    def advance_asset_watermark(self, tenant_id: str, asset_id: str, owner_id: str, watermark_time_s: float) -> bool:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE asset_leases SET watermark_time_s = GREATEST(watermark_time_s, %s), updated_at = NOW() WHERE tenant_id = %s AND asset_id = %s AND owner_id = %s",
                (float(watermark_time_s), tenant_id, asset_id, owner_id),
            )
            updated = cur.rowcount > 0
        conn.commit()
        return updated

    def release_asset_lease(self, tenant_id: str, asset_id: str, owner_id: str) -> bool:
        """Expire lease without deleting row so fencing_token and watermark_time_s remain monotonic."""
        if self.dsn:
            import psycopg
            with psycopg.connect(self.dsn) as connection:
                isolated = PostgresPlatformRepository(conn=connection)
                isolated.dsn = ""
                return isolated.release_asset_lease(tenant_id, asset_id, owner_id)
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE asset_leases SET owner_id = '', lease_expires_at = NOW() - INTERVAL '1 second', updated_at = NOW() WHERE tenant_id = %s AND asset_id = %s AND owner_id = %s",
                (tenant_id, asset_id, owner_id),
            )
            released = cur.rowcount > 0
        conn.commit()
        return released


    def persist_fenced_diagnostic(
        self, *, tenant_id: str, asset_id: str, window_id: str, owner_id: str,
        fencing_token: int, watermark_time_s: float, expected_pending_count: int, record: dict[str, Any],
        attribution: dict[str, Any] | None, asset_status: str, alert_severity: str,
        alert_reason: str, alert_message: str, actor_id: str,
    ) -> tuple[dict[str, Any], dict[str, Any] | None] | None:
        """Use a dedicated transaction/connection, not the shared HTTP repository connection."""
        import psycopg

        dsn = self.dsn or self._get_conn().info.dsn
        with psycopg.connect(dsn) as conn:
            tx = PostgresPlatformRepository(conn=conn)
            with conn.cursor() as cur:
                cur.execute("SELECT asset_id FROM assets WHERE tenant_id=%s AND asset_id=%s FOR UPDATE", (tenant_id, asset_id))
                cur.fetchone()
                cur.execute(
                    "SELECT owner_id, fencing_token, lease_expires_at > clock_timestamp() FROM asset_leases WHERE tenant_id=%s AND asset_id=%s FOR UPDATE",
                    (tenant_id, asset_id),
                )
                lr = cur.fetchone()
                if not lr or lr[0] != owner_id or int(lr[1]) != fencing_token or not lr[2]:
                    return None
                cur.execute(
                    "SELECT COUNT(*) FROM pending_stream_events WHERE tenant_id=%s AND asset_id=%s AND device_time_s<=%s",
                    (tenant_id, asset_id, watermark_time_s),
                )
                count_row = cur.fetchone()
                if count_row is None or int(count_row[0]) != expected_pending_count:
                    return None
                cur.execute(
                    "INSERT INTO lease_fenced_events(tenant_id, asset_id, window_id, fencing_token, owner_id) VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                    (tenant_id, asset_id, window_id, fencing_token, owner_id),
                )
                if not cur.rowcount:
                    return None
                saved = tx.save_diagnostic(tenant_id=tenant_id, asset_id=asset_id, record=record, attribution=attribution, _commit=False)
                tx.update_asset_status(tenant_id, asset_id, asset_status, _commit=False)
                alert = None
                if alert_severity:
                    alert = tx.create_alert(tenant_id, asset_id, alert_severity, alert_reason, alert_message, _commit=False)
                    tx.append_alert_audit(
                        tenant_id=tenant_id, alert_id=alert["alert_id"], actor_id=actor_id,
                        actor_role="system_advisory", prev_state=None, new_state="OPEN", assignee=None,
                        review_note=f"Auto-created from diagnostic {saved['diagnostic_id']} ({record['record_digest'][:12]})",
                        _commit=False,
                    )
                cur.execute(
                    "UPDATE asset_leases SET watermark_time_s=GREATEST(watermark_time_s,%s), updated_at=NOW() WHERE tenant_id=%s AND asset_id=%s",
                    (watermark_time_s, tenant_id, asset_id),
                )
                cur.execute(
                    "DELETE FROM pending_stream_events WHERE tenant_id=%s AND asset_id=%s AND device_time_s<=%s",
                    (tenant_id, asset_id, watermark_time_s),
                )
                return saved, alert

    def allow_shared_request(self, client_key: str, max_requests: int, window_s: float) -> bool:
        """Exact sliding window using one clock and row lock across PostgreSQL replicas."""
        import psycopg

        dsn = self.dsn or self._get_conn().info.dsn
        with psycopg.connect(dsn) as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM api_rate_limits WHERE expires_at<=EXTRACT(EPOCH FROM clock_timestamp())")
            cur.execute(
                "INSERT INTO api_rate_limits VALUES(%s,'[]'::jsonb,EXTRACT(EPOCH FROM clock_timestamp())+%s) ON CONFLICT DO NOTHING",
                (client_key, window_s),
            )
            cur.execute("SELECT hits_json, EXTRACT(EPOCH FROM clock_timestamp()) FROM api_rate_limits WHERE client_key=%s FOR UPDATE", (client_key,))
            row = cur.fetchone()
            if row is None:
                raise RuntimeError("Rate-limit state missing")
            now = float(row[1])
            raw_hits = row[0] if isinstance(row[0], list) else json.loads(row[0])
            hits = [float(t) for t in raw_hits if float(t) > now - window_s]
            if len(hits) >= max_requests:
                return False
            hits.append(now)
            cur.execute(
                "UPDATE api_rate_limits SET hits_json=%s::jsonb, expires_at=%s WHERE client_key=%s",
                (json.dumps(hits), now+window_s, client_key),
            )
            return True

    # ── Incident Command Center isolated demo sessions (MX-H01, MX-H05) ──────────
    def create_demo_session(self, *, session_id: str, tenant_id: str, asset_id: str, title: str, created_by: str) -> dict[str, Any]:
        import time as _t

        now = _t.time()
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO demo_sessions(session_id, tenant_id, asset_id, title, created_by, status, active_step, reset_count, created_at, updated_at) VALUES(%s,%s,%s,%s,%s,'CREATED','baseline',0,%s,%s)",
                (session_id, tenant_id, asset_id, title, created_by, now, now),
            )
        conn.commit()
        return self.get_demo_session(tenant_id, session_id) or {}

    def get_demo_session(self, tenant_id: str, session_id: str) -> dict[str, Any] | None:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute("SELECT session_id, tenant_id, asset_id, title, created_by, status, active_step, reset_count, created_at, updated_at FROM demo_sessions WHERE tenant_id=%s AND session_id=%s", (tenant_id, session_id))
            row = cur.fetchone()
            cols = [d[0] for d in (cur.description or ())]
        return dict(zip(cols, row, strict=True)) if row else None

    def list_demo_sessions(self, tenant_id: str, limit: int = 30) -> list[dict[str, Any]]:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute("SELECT session_id, tenant_id, asset_id, title, created_by, status, active_step, reset_count, created_at, updated_at FROM demo_sessions WHERE tenant_id=%s ORDER BY updated_at DESC LIMIT %s", (tenant_id, limit))
            rows = cur.fetchall()
            cols = [d[0] for d in (cur.description or ())]
        return [dict(zip(cols, r, strict=True)) for r in rows]

    def update_demo_session_state(self, tenant_id: str, session_id: str, *, status: str, active_step: str) -> bool:
        import time as _t

        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute("UPDATE demo_sessions SET status=%s, active_step=%s, updated_at=%s WHERE tenant_id=%s AND session_id=%s", (status, active_step, _t.time(), tenant_id, session_id))
            ok = cur.rowcount > 0
        conn.commit()
        return ok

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
        import time as _t

        now = _t.time()
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO demo_session_runs(
                    run_id, session_id, tenant_id, asset_id, scenario_id, seed, severity,
                    provenance_label, synthetic_or_demo, diagnostic_id, alert_id, record_digest,
                    model_id, registry_generation, summary_json, created_at
                ) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s)""",
                (run_id, session_id, tenant_id, asset_id, scenario_id, seed, severity, provenance_label, bool(synthetic_or_demo), diagnostic_id, alert_id, record_digest, model_id, registry_generation, json.dumps(summary, sort_keys=True), now),
            )
            cur.execute("SELECT run_id, session_id, tenant_id, asset_id, scenario_id, seed, severity, provenance_label, synthetic_or_demo, diagnostic_id, alert_id, record_digest, model_id, registry_generation, summary_json, created_at FROM demo_session_runs WHERE tenant_id=%s AND run_id=%s", (tenant_id, run_id))
            row = cur.fetchone()
            cols = [d[0] for d in (cur.description or ())]
        conn.commit()
        if not row:
            return {}
        d = dict(zip(cols, row, strict=True))
        raw_s = d.pop("summary_json")
        d["summary"] = raw_s if isinstance(raw_s, dict) else json.loads(raw_s)
        return d

    def list_demo_session_runs(self, tenant_id: str, session_id: str) -> list[dict[str, Any]]:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute("SELECT run_id, session_id, tenant_id, asset_id, scenario_id, seed, severity, provenance_label, synthetic_or_demo, diagnostic_id, alert_id, record_digest, model_id, registry_generation, summary_json, created_at FROM demo_session_runs WHERE tenant_id=%s AND session_id=%s ORDER BY created_at ASC", (tenant_id, session_id))
            rows = cur.fetchall()
            cols = [d[0] for d in (cur.description or ())]
        out = []
        for r in rows:
            d = dict(zip(cols, r, strict=True))
            raw_s = d.pop("summary_json")
            d["summary"] = raw_s if isinstance(raw_s, dict) else json.loads(raw_s)
            out.append(d)
        return out

    def reset_demo_session(self, tenant_id: str, session_id: str) -> dict[str, Any] | None:
        import time as _t

        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute("DELETE FROM demo_session_runs WHERE tenant_id=%s AND session_id=%s", (tenant_id, session_id))
            cur.execute("UPDATE demo_sessions SET status='CREATED', active_step='baseline', reset_count=reset_count+1, updated_at=%s WHERE tenant_id=%s AND session_id=%s", (_t.time(), tenant_id, session_id))
        conn.commit()
        return self.get_demo_session(tenant_id, session_id)
