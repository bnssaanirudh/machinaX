"""Bounded, sharded multi-worker telemetry processor guaranteeing per-asset order (C182).

Uses deterministic consistent-hash sharding (sha256(tenant:asset) % n_workers) so every event
for the same (tenant_id, asset_id) is processed sequentially by a single worker while distinct
assets process concurrently across workers. Enforces bounded queues for explicit backpressure
(rejects instead of unbounded RAM growth) and graceful drain on shutdown.
"""

from __future__ import annotations

import hashlib
import queue
import threading
import time
from collections.abc import Callable
from typing import Any

from machinasense.schemas_v2 import TelemetryEnvelopeV2


class ShardedTelemetryDispatcher:
    """In-process multi-worker shard dispatcher preserving per-(tenant, asset) FIFO order."""

    def __init__(
        self,
        handler: Callable[[TelemetryEnvelopeV2], Any],
        *,
        n_workers: int = 4,
        max_queue_per_worker: int = 256,
    ) -> None:
        if n_workers < 1 or max_queue_per_worker < 1:
            raise ValueError("n_workers and max_queue_per_worker must be >= 1")
        self._handler = handler
        self.n_workers = n_workers
        self.max_queue_per_worker = max_queue_per_worker
        self._queues: list[queue.Queue[TelemetryEnvelopeV2 | None]] = [
            queue.Queue(maxsize=max_queue_per_worker) for _ in range(n_workers)
        ]
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()
        self._stats = {
            "enqueued": 0,
            "processed": 0,
            "backpressure_rejected": 0,
            "handler_errors": 0,
            "lag_ms_last": 0.0,
        }
        self._running = False

    @staticmethod
    def _shard_for(tenant_id: str, asset_id: str, n_workers: int) -> int:
        digest = hashlib.sha256(f"{tenant_id}:{asset_id}".encode()).digest()
        return int.from_bytes(digest[:4], "big") % n_workers

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._threads = [
            threading.Thread(target=self._run_worker, args=(i,), daemon=True, name=f"msx-shard-{i}")
            for i in range(self.n_workers)
        ]
        for t in self._threads:
            t.start()

    def _run_worker(self, shard_idx: int) -> None:
        q = self._queues[shard_idx]
        while True:
            item = q.get()
            if item is None:
                q.task_done()
                break
            try:
                self._handler(item)
                lag = max(0.0, (time.time() - float(item.ingest_time_s)) * 1000.0)
                with self._lock:
                    self._stats["processed"] += 1
                    self._stats["lag_ms_last"] = round(lag, 3)
            except Exception:
                with self._lock:
                    self._stats["handler_errors"] += 1
            finally:
                q.task_done()

    def submit(self, env: TelemetryEnvelopeV2) -> bool:
        """Non-blocking enqueue returning False under backpressure instead of growing memory unboundedly."""
        idx = self._shard_for(env.tenant_id, env.asset_id, self.n_workers)
        try:
            self._queues[idx].put_nowait(env)
            with self._lock:
                self._stats["enqueued"] += 1
            return True
        except queue.Full:
            with self._lock:
                self._stats["backpressure_rejected"] += 1
            return False

    def flush(self, timeout_s: float = 10.0) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if all(q.unfinished_tasks == 0 for q in self._queues):
                return
            time.sleep(0.01)

    def stop(self, timeout_s: float = 10.0) -> None:
        if not self._running:
            return
        for q in self._queues:
            q.put(None)
        for t in self._threads:
            t.join(timeout=timeout_s)
        self._running = False

    def metrics(self) -> dict[str, Any]:
        with self._lock:
            snap = dict(self._stats)
        snap["queue_depth_total"] = sum(q.qsize() for q in self._queues)
        snap["n_workers"] = self.n_workers
        snap["max_queue_total"] = self.n_workers * self.max_queue_per_worker
        snap["running"] = self._running
        return snap
