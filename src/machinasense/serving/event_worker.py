"""Durable outbox event processor with exponential backoff retries & dead-letter queue (C133).

Explicitly provides AT-LEAST-ONCE local processing with idempotent consumer keys.
Does NOT claim distributed network-wide exactly-once delivery.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

from machinasense.storage.repository import PlatformRepository


class OutboxEventWorker:
    def __init__(
        self,
        repo: PlatformRepository,
        *,
        max_attempts: int = 3,
        base_backoff_s: float = 0.05,
    ) -> None:
        self.repo = repo
        self.max_attempts = max_attempts
        self.base_backoff_s = base_backoff_s

    def process_batch(
        self,
        handler: Callable[[dict[str, Any]], None],
        *,
        batch_size: int = 50,
    ) -> dict[str, int]:
        now = time.time()
        with self.repo._lock:
            rows = self.repo.conn.execute(
                "SELECT * FROM outbox_events WHERE status='PENDING' AND next_retry_at <= ? ORDER BY created_at ASC LIMIT ?",
                (now, batch_size),
            ).fetchall()

        delivered = retried = dead = 0
        for row in rows:
            ev_id = str(row["event_id"])
            attempts = int(row["attempts"]) + 1
            payload = json.loads(row["payload_json"])
            try:
                handler(payload)
                with self.repo._lock:
                    self.repo.conn.execute(
                        "UPDATE outbox_events SET status='DELIVERED', attempts=?, last_error='' WHERE event_id=?",
                        (attempts, ev_id),
                    )
                delivered += 1
            except Exception as exc:
                err_s = f"{type(exc).__name__}: {exc}"
                if attempts >= self.max_attempts:
                    with self.repo._lock:
                        self.repo.conn.execute(
                            "UPDATE outbox_events SET status='DEAD_LETTER', attempts=?, last_error=? WHERE event_id=?",
                            (attempts, err_s, ev_id),
                        )
                    dead += 1
                else:
                    delay = self.base_backoff_s * (2 ** (attempts - 1))
                    with self.repo._lock:
                        self.repo.conn.execute(
                            "UPDATE outbox_events SET attempts=?, next_retry_at=?, last_error=? WHERE event_id=?",
                            (attempts, time.time() + delay, err_s, ev_id),
                        )
                    retried += 1
        return {"delivered": delivered, "retried": retried, "dead_letter": dead}

    def counts(self) -> dict[str, int]:
        with self.repo._lock:
            rows = self.repo.conn.execute("SELECT status, COUNT(*) AS cnt FROM outbox_events GROUP BY status").fetchall()
        out = {"PENDING": 0, "DELIVERED": 0, "DEAD_LETTER": 0}
        for r in rows:
            out[str(r["status"])] = int(r["cnt"])
        return out
