"""Durable outbox event processor with exponential backoff retries & dead-letter queue (C133).

Backend-agnostic across SQLite PlatformRepository and PostgreSQL PostgresPlatformRepository
(uses repository methods instead of raw SQLite conn / '?' queries).
Explicitly provides AT-LEAST-ONCE processing with idempotent consumer keys.
Does NOT claim distributed network-wide exactly-once delivery.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, Protocol


class OutboxRepoProtocol(Protocol):
    def claim_outbox_pending(self, *, now_epoch_s: float, limit: int = 50) -> list[dict[str, Any]]: ...
    def mark_outbox_delivered(self, event_id: str, attempts: int) -> None: ...
    def mark_outbox_retry(self, event_id: str, attempts: int, next_retry_epoch_s: float, error_msg: str) -> None: ...
    def mark_outbox_dead_letter(self, event_id: str, attempts: int, error_msg: str) -> None: ...
    def outbox_counts(self) -> dict[str, int]: ...


class OutboxEventWorker:
    def __init__(
        self,
        repo: OutboxRepoProtocol,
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
        rows = self.repo.claim_outbox_pending(now_epoch_s=time.time(), limit=batch_size)
        delivered = retried = dead = 0
        for row in rows:
            ev_id = str(row["event_id"])
            attempts = int(row["attempts"]) + 1
            payload = row["payload"]
            try:
                handler(payload)
                self.repo.mark_outbox_delivered(ev_id, attempts)
                delivered += 1
            except Exception as exc:
                err_s = f"{type(exc).__name__}: {exc}"
                if attempts >= self.max_attempts:
                    self.repo.mark_outbox_dead_letter(ev_id, attempts, err_s)
                    dead += 1
                else:
                    delay = self.base_backoff_s * (2 ** (attempts - 1))
                    self.repo.mark_outbox_retry(ev_id, attempts, time.time() + delay, err_s)
                    retried += 1
        return {"delivered": delivered, "retried": retried, "dead_letter": dead}

    def counts(self) -> dict[str, int]:
        return self.repo.outbox_counts()
