"""Persistent transactional SQLite audit store, migrations, outbox, hash chain, and feedback (C43, C78, C84, C88)."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from machinasense.hashing import sha256_canonical
from machinasense.schemas import PredictionRecord

SCHEMA_MIGRATIONS: list[tuple[int, str]] = [
    (
        1,
        """
        CREATE TABLE IF NOT EXISTS predictions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_key TEXT NOT NULL UNIQUE,
            sample_id TEXT NOT NULL,
            work_unit_id TEXT NOT NULL,
            dataset_id TEXT NOT NULL,
            model_id TEXT NOT NULL,
            model_hash TEXT NOT NULL,
            abstain INTEGER NOT NULL,
            record_json TEXT NOT NULL,
            record_digest TEXT NOT NULL,
            prev_chain_hash TEXT NOT NULL,
            chain_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_predictions_sample ON predictions(sample_id);
        """,
    ),
    (
        2,
        """
        CREATE TABLE IF NOT EXISTS alert_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            alert_id TEXT NOT NULL UNIQUE,
            asset_id TEXT NOT NULL,
            component TEXT NOT NULL,
            state TEXT NOT NULL,
            reason TEXT NOT NULL,
            acknowledged INTEGER NOT NULL DEFAULT 0,
            ack_by TEXT,
            ack_at TEXT,
            created_at TEXT NOT NULL
        );
        """,
    ),
    (
        3,
        """
        CREATE TABLE IF NOT EXISTS operator_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            feedback_key TEXT NOT NULL UNIQUE,
            event_key TEXT NOT NULL,
            model_id TEXT NOT NULL,
            model_version TEXT NOT NULL,
            disposition TEXT NOT NULL CHECK(disposition IN ('confirmed','rejected','reviewed','uncertain')),
            operator_role TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            quarantined INTEGER NOT NULL DEFAULT 0,
            contradiction_flag INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS outbox (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_key TEXT NOT NULL UNIQUE,
            payload_json TEXT NOT NULL,
            published INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        """,
    ),
]


def _utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class SQLiteAuditStore:
    """Durable, WAL-mode SQLite audit store with migrations, idempotency, and hash chain."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(
            str(db_path), timeout=15.0, isolation_level=None, check_same_thread=False
        )
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute("PRAGMA synchronous=FULL;")
        self.conn.execute("PRAGMA foreign_keys=ON;")
        self._apply_migrations()

    def _apply_migrations(self) -> None:
        self.conn.execute("BEGIN IMMEDIATE;")
        try:
            self.conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);"
            )
            applied = {
                int(r["version"])
                for r in self.conn.execute("SELECT version FROM schema_migrations").fetchall()
            }
            for ver, sql in SCHEMA_MIGRATIONS:
                if ver not in applied:
                    for stmt in sql.split(";"):
                        cleaned = stmt.strip()
                        if cleaned:
                            self.conn.execute(cleaned)
                    self.conn.execute(
                        "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                        (ver, _utc_now()),
                    )
            self.conn.execute("COMMIT;")
        except Exception:
            self.conn.execute("ROLLBACK;")
            raise

    def close(self) -> None:
        self.conn.close()

    def current_schema_version(self) -> int:
        row = self.conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
        return int(row["v"]) if row and row["v"] is not None else 0

    def record_prediction_atomic(
        self,
        rec: PredictionRecord,
        *,
        event_key: str | None = None,
        enqueue_outbox: bool = True,
        fail_after_insert_for_test: bool = False,
    ) -> tuple[bool, str]:
        """Atomically insert prediction + hash-chain link + optional outbox row.

        Returns ``(inserted, chain_hash)``. Duplicate ``event_key`` is idempotently ignored.
        Note: append-only hash chain detects accidental tampering; it does NOT prove human
        authorization of a decision without external PKI/signing.
        """
        sealed = rec.sealed() if not rec.record_digest else rec
        ek = event_key or f"{sealed.dataset_id}:{sealed.sample_id}:{sealed.model_id}:{sealed.observed_until}"
        rec_json = json.dumps(sealed.model_dump(mode="json"), sort_keys=True)

        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE;")
            try:
                existing = self.conn.execute(
                    "SELECT chain_hash FROM predictions WHERE event_key = ?", (ek,)
                ).fetchone()
                if existing is not None:
                    self.conn.execute("COMMIT;")
                    return False, str(existing["chain_hash"])

                last = self.conn.execute(
                    "SELECT chain_hash FROM predictions ORDER BY id DESC LIMIT 1"
                ).fetchone()
                prev_hash = str(last["chain_hash"]) if last else ("0" * 64)
                chain_hash = sha256_canonical(
                    {"prev": prev_hash, "event_key": ek, "record_digest": sealed.record_digest}
                )
                now = _utc_now()
                self.conn.execute(
                    """
                    INSERT INTO predictions(
                        event_key, sample_id, work_unit_id, dataset_id, model_id, model_hash,
                        abstain, record_json, record_digest, prev_chain_hash, chain_hash, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ek,
                        sealed.sample_id,
                        sealed.work_unit_id,
                        sealed.dataset_id,
                        sealed.model_id,
                        sealed.model_hash,
                        int(sealed.abstain),
                        rec_json,
                        sealed.record_digest,
                        prev_hash,
                        chain_hash,
                        now,
                    ),
                )
                if fail_after_insert_for_test:
                    raise RuntimeError("Simulated crash before COMMIT")
                if enqueue_outbox:
                    self.conn.execute(
                        "INSERT INTO outbox(event_key, payload_json, published, created_at) VALUES (?, ?, 0, ?)",
                        (ek, rec_json, now),
                    )
                self.conn.execute("COMMIT;")
                return True, chain_hash
            except Exception:
                self.conn.execute("ROLLBACK;")
                raise

    def record_prediction(self, rec: PredictionRecord) -> tuple[bool, str]:
        return self.record_prediction_atomic(rec)

    def verify_integrity_chain(self) -> tuple[bool, str]:
        """Recompute entire logical hash chain and every record digest to detect tampering."""
        rows = self.conn.execute("SELECT * FROM predictions ORDER BY id ASC").fetchall()
        expected_prev = "0" * 64
        for r in rows:
            if str(r["prev_chain_hash"]) != expected_prev:
                return False, f"Broken chain link at id={r['id']}"
            rec = PredictionRecord.model_validate(json.loads(r["record_json"]))
            if rec.record_digest != str(r["record_digest"]):
                return False, f"Record digest mismatch at id={r['id']}"
            if (
                rec.model_hash != str(r["model_hash"])
                or rec.sample_id != str(r["sample_id"])
                or rec.dataset_id != str(r["dataset_id"])
                or rec.model_id != str(r["model_id"])
                or int(rec.abstain) != int(r["abstain"])
            ):
                return False, f"Indexed column mismatch vs sealed record_json at id={r['id']}"
            expected_chain = sha256_canonical(
                {"prev": expected_prev, "event_key": r["event_key"], "record_digest": r["record_digest"]}
            )
            if str(r["chain_hash"]) != expected_chain:
                return False, f"Chain hash mismatch at id={r['id']}"
            expected_prev = expected_chain
        return True, f"OK ({len(rows)} records verified)"

    def record_feedback(
        self,
        *,
        feedback_key: str,
        event_key: str,
        model_id: str,
        model_version: str,
        disposition: str,
        operator_role: str,
        notes: str = "",
        quarantined: bool = False,
    ) -> dict[str, Any]:
        """Store operator review/confirmation SEPARATELY from frozen evidence (C78).

        Never mutates ``predictions`` rows and never triggers unsupervised promotion.
        Detects duplicates and flags contradictory feedback on the same ``event_key``.
        """
        if disposition not in {"confirmed", "rejected", "reviewed", "uncertain"}:
            raise ValueError(f"Invalid disposition: {disposition}")
        self.conn.execute("BEGIN IMMEDIATE;")
        try:
            dup = self.conn.execute(
                "SELECT id FROM operator_feedback WHERE feedback_key = ?", (feedback_key,)
            ).fetchone()
            if dup is not None:
                self.conn.execute("COMMIT;")
                return {"inserted": False, "duplicate": True, "contradiction": False}

            prior = self.conn.execute(
                "SELECT disposition FROM operator_feedback WHERE event_key = ?", (event_key,)
            ).fetchall()
            prior_disps = {str(p["disposition"]) for p in prior}
            contradiction = (
                ("confirmed" in prior_disps and disposition == "rejected")
                or ("rejected" in prior_disps and disposition == "confirmed")
            )
            self.conn.execute(
                """
                INSERT INTO operator_feedback(
                    feedback_key, event_key, model_id, model_version, disposition,
                    operator_role, notes, quarantined, contradiction_flag, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    feedback_key,
                    event_key,
                    model_id,
                    model_version,
                    disposition,
                    operator_role,
                    notes,
                    int(quarantined),
                    int(contradiction),
                    _utc_now(),
                ),
            )
            self.conn.execute("COMMIT;")
            return {"inserted": True, "duplicate": False, "contradiction": contradiction}
        except Exception:
            self.conn.execute("ROLLBACK;")
            raise

    def record_alert(
        self,
        *,
        alert_id: str,
        asset_id: str,
        component: str,
        state: str,
        reason: str,
    ) -> bool:
        self.conn.execute("BEGIN IMMEDIATE;")
        try:
            cur = self.conn.execute(
                """
                INSERT OR IGNORE INTO alert_events(alert_id, asset_id, component, state, reason, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (alert_id, asset_id, component, state, reason, _utc_now()),
            )
            self.conn.execute("COMMIT;")
            return cur.rowcount > 0
        except Exception:
            self.conn.execute("ROLLBACK;")
            raise

    def acknowledge_alert(self, alert_id: str, ack_by: str) -> bool:
        cur = self.conn.execute(
            "UPDATE alert_events SET acknowledged = 1, ack_by = ?, ack_at = ? WHERE alert_id = ?",
            (ack_by, _utc_now(), alert_id),
        )
        return cur.rowcount > 0

    def count_predictions(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) AS n FROM predictions").fetchone()
        return int(row["n"]) if row else 0

    def count_outbox_pending(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) AS n FROM outbox WHERE published = 0").fetchone()
        return int(row["n"]) if row else 0
