"""Production PostgreSQL / TimescaleDB repository using psycopg v3 (C131, C132, C134).

Uses parameterized queries exclusively, enforces tenant_id scoping on every query/mutation,
and keeps SQLite compatibility via ``PlatformRepository`` in ``repository.py``.
"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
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

    def create_org(self, tenant_id: str, name: str) -> None:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO organizations(tenant_id, name, active) VALUES (%s, %s, TRUE) ON CONFLICT (tenant_id) DO NOTHING",
                (tenant_id, name),
            )
        conn.commit()

    def list_assets(self, tenant_id: str) -> list[dict[str, Any]]:
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT tenant_id, asset_id, asset_type, display_name, location, status FROM assets WHERE tenant_id = %s ORDER BY asset_id",
                (tenant_id,),
            )
            cols = [d[0] for d in (cur.description or ())]
            return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]

    def insert_telemetry_idempotent(self, env: TelemetryEnvelopeV2) -> bool:
        """Transactional insert into telemetry_points + outbox_events scoped by tenant_id."""
        conn = self._get_conn()
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO telemetry_points
                   (tenant_id, asset_id, sensor_id, sequence, device_time_s, unit, value, source_protocol, acquisition_type, quality_flags_json)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                   ON CONFLICT DO NOTHING""",
                (
                    env.tenant_id,
                    env.asset_id,
                    env.sensor_id,
                    env.sequence,
                    env.device_time_s,
                    env.unit,
                    env.value,
                    env.source_protocol,
                    env.acquisition_type,
                    json.dumps(list(env.quality_flags)),
                ),
            )
            inserted = bool(cur.rowcount and cur.rowcount > 0)
            if inserted:
                cur.execute(
                    """INSERT INTO outbox_events(event_id, tenant_id, event_type, payload_json, status, attempts)
                       VALUES (%s, %s, %s, %s::jsonb, 'PENDING', 0)
                       ON CONFLICT (event_id) DO NOTHING""",
                    (env.event_key(), env.tenant_id, "telemetry.ingested", env.model_dump_json()),
                )
        conn.commit()
        return inserted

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
    def pg_dump_command(db_url_env: str = "MACHINASENSE_DATABASE_URL", out_file: str = "backup.dump") -> Sequence[str]:
        return ("pg_dump", "--format=custom", f"--dbname=${db_url_env}", f"--file={out_file}")

    @staticmethod
    def pg_restore_command(db_url_env: str = "MACHINASENSE_DATABASE_URL", dump_file: str = "backup.dump") -> Sequence[str]:
        return ("pg_restore", "--clean", "--if-exists", f"--dbname=${db_url_env}", dump_file)

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

