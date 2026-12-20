"""Read-only industrial gateway with health checks, backpressure, clock-skew detection & isolation (C106)."""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Literal

from machinasense.schemas_v2 import TelemetryEnvelopeV2

BackpressurePolicy = Literal["drop_oldest", "reject_newest"]


@dataclass
class AssetGatewayQueue:
    """Bounded per-asset telemetry queue ensuring strict isolation between assets/tenants."""

    tenant_id: str
    asset_id: str
    max_buffer_size: int = 256
    backpressure_policy: BackpressurePolicy = "drop_oldest"
    max_clock_skew_s: float = 5.0
    max_seen_keys: int = 4096
    events: deque[TelemetryEnvelopeV2] = field(default_factory=deque)
    seen_keys: deque[str] = field(default_factory=deque)
    _seen_set: set[str] = field(default_factory=set)
    last_device_time_s: dict[str, float] = field(default_factory=dict)
    accepted: int = 0
    duplicates: int = 0
    dropped_backpressure: int = 0
    rejected_backpressure: int = 0
    clock_skew_events: int = 0
    out_of_order_events: int = 0
    last_ingest_wall_s: float = 0.0

    def ingest(self, env: TelemetryEnvelopeV2) -> str:
        if env.tenant_id != self.tenant_id or env.asset_id != self.asset_id:
            raise ValueError(
                f"Asset/tenant isolation violation: queue=({self.tenant_id},{self.asset_id}) "
                f"got=({env.tenant_id},{env.asset_id})"
            )
        key = env.event_key()
        if key in self._seen_set:
            self.duplicates += 1
            return "DUPLICATE"

        skew = abs(env.ingest_time_s - env.device_time_s)
        flags = list(env.quality_flags)
        if skew > self.max_clock_skew_s:
            self.clock_skew_events += 1
            if "CLOCK_SKEW" not in flags:
                flags.append("CLOCK_SKEW")

        prev_dt = self.last_device_time_s.get(env.sensor_id)
        if prev_dt is not None and env.device_time_s < prev_dt:
            self.out_of_order_events += 1
            if "OUT_OF_ORDER" not in flags:
                flags.append("OUT_OF_ORDER")
        else:
            self.last_device_time_s[env.sensor_id] = env.device_time_s

        if len(flags) != len(env.quality_flags):
            env = env.model_copy(update={"quality_flags": tuple(flags)})

        if len(self.events) >= self.max_buffer_size:
            if self.backpressure_policy == "reject_newest":
                self.rejected_backpressure += 1
                return "REJECTED_BACKPRESSURE"
            self.events.popleft()
            self.dropped_backpressure += 1

        self.events.append(env)
        if len(self.seen_keys) >= self.max_seen_keys:
            old = self.seen_keys.popleft()
            self._seen_set.discard(old)
        self.seen_keys.append(key)
        self._seen_set.add(key)
        self.accepted += 1
        self.last_ingest_wall_s = time.monotonic()
        return "ACCEPTED"

    def drain(self, max_items: int = 100) -> list[TelemetryEnvelopeV2]:
        out: list[TelemetryEnvelopeV2] = []
        while self.events and len(out) < max_items:
            out.append(self.events.popleft())
        return out


class IndustrialGateway:
    """Thread-safe multi-tenant, multi-asset read-only telemetry gateway."""

    def __init__(
        self,
        *,
        max_buffer_per_asset: int = 256,
        max_assets: int = 128,
        backpressure_policy: BackpressurePolicy = "drop_oldest",
        max_clock_skew_s: float = 5.0,
    ) -> None:
        self.max_buffer_per_asset = max_buffer_per_asset
        self.max_assets = max_assets
        self.backpressure_policy = backpressure_policy
        self.max_clock_skew_s = max_clock_skew_s
        self._queues: dict[tuple[str, str], AssetGatewayQueue] = {}
        self._lock = threading.RLock()
        self._connections: dict[str, dict[str, Any]] = {}
        self._rejected_unknown = 0
        self._started_monotonic = time.monotonic()

    def register_connection(self, source_name: str, *, protocol: str, connected: bool, detail: str = "") -> None:
        with self._lock:
            self._connections[source_name] = {
                "protocol": protocol,
                "connected": connected,
                "detail": detail,
                "updated_monotonic": time.monotonic(),
            }

    def ingest(self, env: TelemetryEnvelopeV2) -> str:
        with self._lock:
            k = (env.tenant_id, env.asset_id)
            q = self._queues.get(k)
            if q is None:
                if len(self._queues) >= self.max_assets:
                    self._rejected_unknown += 1
                    return "REJECTED_MAX_ASSETS"
                q = AssetGatewayQueue(
                    tenant_id=env.tenant_id,
                    asset_id=env.asset_id,
                    max_buffer_size=self.max_buffer_per_asset,
                    backpressure_policy=self.backpressure_policy,
                    max_clock_skew_s=self.max_clock_skew_s,
                )
                self._queues[k] = q
            return q.ingest(env)

    def drain_asset(self, tenant_id: str, asset_id: str, max_items: int = 100) -> list[TelemetryEnvelopeV2]:
        with self._lock:
            q = self._queues.get((tenant_id, asset_id))
            return q.drain(max_items) if q is not None else []

    def health(self) -> dict[str, Any]:
        with self._lock:
            total_acc = sum(q.accepted for q in self._queues.values())
            total_dup = sum(q.duplicates for q in self._queues.values())
            total_drop = sum(q.dropped_backpressure for q in self._queues.values())
            total_rej = sum(q.rejected_backpressure for q in self._queues.values()) + self._rejected_unknown
            total_skew = sum(q.clock_skew_events for q in self._queues.values())
            total_ooo = sum(q.out_of_order_events for q in self._queues.values())
            conns_up = sum(1 for c in self._connections.values() if c["connected"])
            degraded = bool(self._connections) and conns_up < len(self._connections)
            return {
                "status": "degraded" if degraded else "ok",
                "read_only": True,
                "actuation_enabled": False,
                "uptime_s": round(time.monotonic() - self._started_monotonic, 2),
                "assets_active": len(self._queues),
                "queued_total": sum(len(q.events) for q in self._queues.values()),
                "accepted_total": total_acc,
                "duplicates_total": total_dup,
                "dropped_backpressure_total": total_drop,
                "rejected_total": total_rej,
                "clock_skew_events_total": total_skew,
                "out_of_order_events_total": total_ooo,
                "connections": {
                    name: {"protocol": c["protocol"], "connected": c["connected"], "detail": c["detail"]}
                    for name, c in self._connections.items()
                },
            }
