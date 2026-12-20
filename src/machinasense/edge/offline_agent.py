"""Offline-first edge agent with local buffering, audit persistence, and idempotent sync (C143)."""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from machinasense.schemas import PredictionRecord
from machinasense.schemas_v2 import TelemetryEnvelopeV2


class OfflineEdgeAgent:
    """Stores telemetry & sealed local predictions during network outages; syncs idempotently when online."""

    def __init__(self, db_path: Path | str, *, asset_id: str, tenant_id: str = "default") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.asset_id = asset_id
        self.tenant_id = tenant_id
        self.conn = sqlite3.connect(str(self.db_path), isolation_level=None)
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS edge_sync_queue (event_key TEXT PRIMARY KEY, kind TEXT NOT NULL, payload_json TEXT NOT NULL, synced INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL)"
        )

    def buffer_telemetry(self, env: TelemetryEnvelopeV2) -> bool:
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO edge_sync_queue(event_key, kind, payload_json, synced, created_at) VALUES(?,?,?,0,?)",
            (env.event_key(), "telemetry", env.model_dump_json(), time.time()),
        )
        return cur.rowcount > 0

    def buffer_prediction(self, rec: PredictionRecord) -> bool:
        sealed = rec.sealed()
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO edge_sync_queue(event_key, kind, payload_json, synced, created_at) VALUES(?,?,?,0,?)",
            (f"pred:{sealed.record_digest}", "prediction", sealed.model_dump_json(), time.time()),
        )
        return cur.rowcount > 0

    def pending_count(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM edge_sync_queue WHERE synced=0").fetchone()[0])

    def sync_when_online(self, uploader: Callable[[str, dict[str, Any]], bool]) -> dict[str, int]:
        rows = self.conn.execute(
            "SELECT event_key, kind, payload_json FROM edge_sync_queue WHERE synced=0 ORDER BY created_at ASC"
        ).fetchall()
        synced = failed = 0
        for ev_key, kind, pjson in rows:
            if uploader(str(kind), json.loads(pjson)):
                self.conn.execute("UPDATE edge_sync_queue SET synced=1 WHERE event_key=?", (ev_key,))
                synced += 1
            else:
                failed += 1
        return {"synced": synced, "failed": failed, "pending_remaining": self.pending_count()}

    def close(self) -> None:
        self.conn.close()
