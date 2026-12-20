"""Hardware-agnostic read-only gateway, bounded streaming buffers, and deterministic replay (C44, C81, C83)."""

from __future__ import annotations

import json
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from machinasense.schemas import VALID_UNITS


@dataclass(frozen=True)
class TelemetryEvent:
    asset_id: str
    channel: str
    sequence: int
    device_time_s: float
    ingest_time_s: float
    value: float | None
    unit: str
    synthetic_or_recorded: str = "recorded"
    quality_flags: tuple[str, ...] = ()


@dataclass
class AssetStreamBuffer:
    """Bounded per-asset causal ring buffer rejecting future leakage and handling late/dup events."""

    asset_id: str
    max_size: int = 128
    expected_units: dict[str, str] = field(default_factory=dict)
    events: deque[TelemetryEvent] = field(init=False)
    seen_keys: set[tuple[str, int]] = field(default_factory=set)
    last_device_time: dict[str, float] = field(default_factory=dict)
    stats: dict[str, int] = field(
        default_factory=lambda: {
            "accepted": 0,
            "duplicates": 0,
            "late": 0,
            "dropped_backpressure": 0,
            "unit_errors": 0,
        }
    )

    def __post_init__(self) -> None:
        self.events = deque()

    def ingest(self, ev: TelemetryEvent, *, watermark_time_s: float | None = None) -> str:
        if ev.asset_id != self.asset_id:
            raise ValueError(f"Asset isolation violation: got '{ev.asset_id}' on buffer '{self.asset_id}'")
        if ev.unit not in VALID_UNITS:
            self.stats["unit_errors"] += 1
            raise ValueError(f"Invalid unit '{ev.unit}'")
        if ev.channel in self.expected_units and self.expected_units[ev.channel] != ev.unit:
            self.stats["unit_errors"] += 1
            raise ValueError(
                f"Unit conflict on {ev.channel}: got {ev.unit}, expected {self.expected_units[ev.channel]}"
            )
        if watermark_time_s is not None and ev.device_time_s > watermark_time_s:
            # Causal boundary guard: never accept future events into an observed-until window
            raise ValueError(
                f"Future event rejected: device_time_s={ev.device_time_s} > watermark={watermark_time_s}"
            )

        dedup_key = (ev.channel, ev.sequence)
        if dedup_key in self.seen_keys:
            self.stats["duplicates"] += 1
            return "DUPLICATE"

        prev_t = self.last_device_time.get(ev.channel)
        status = "ACCEPTED"
        if prev_t is not None and ev.device_time_s < prev_t:
            self.stats["late"] += 1
            status = "ACCEPTED_LATE"
        else:
            self.last_device_time[ev.channel] = ev.device_time_s

        if len(self.events) >= self.max_size:
            evicted = self.events.popleft()
            self.seen_keys.discard((evicted.channel, evicted.sequence))
            self.stats["dropped_backpressure"] += 1

        self.events.append(ev)
        self.seen_keys.add(dedup_key)
        self.stats["accepted"] += 1
        return status

    def window_until(self, observed_until_s: float) -> list[TelemetryEvent]:
        """Return events strictly sorted by device time <= ``observed_until_s``."""
        return sorted(
            [e for e in self.events if e.device_time_s <= observed_until_s],
            key=lambda e: (e.device_time_s, e.sequence),
        )


class ReadOnlyReplayGateway:
    """Deterministic time-ordered replay from JSONL recordings with explicit synthetic/recorded flag."""

    def __init__(self, expected_units: dict[str, str] | None = None, max_buffer_size: int = 128) -> None:
        self.expected_units = dict(expected_units or {})
        self.max_buffer_size = max_buffer_size
        self.buffers: dict[str, AssetStreamBuffer] = {}

    def get_buffer(self, asset_id: str) -> AssetStreamBuffer:
        if asset_id not in self.buffers:
            self.buffers[asset_id] = AssetStreamBuffer(
                asset_id=asset_id,
                max_size=self.max_buffer_size,
                expected_units=self.expected_units,
            )
        return self.buffers[asset_id]

    def replay_events(
        self,
        events: list[TelemetryEvent],
        *,
        speed: float = 0.0,
    ) -> dict[str, Any]:
        """Replay events in deterministic time order; ``speed=0`` skips wall-clock sleep."""
        ordered = sorted(events, key=lambda e: (e.device_time_s, e.asset_id, e.channel, e.sequence))
        outcomes: list[dict[str, Any]] = []
        prev_t: float | None = None
        for ev in ordered:
            if speed > 0.0 and prev_t is not None and ev.device_time_s > prev_t:
                delay = min(0.05, (ev.device_time_s - prev_t) / speed)
                time.sleep(delay)
            prev_t = ev.device_time_s
            st = self.get_buffer(ev.asset_id).ingest(ev)
            outcomes.append(
                {
                    "asset_id": ev.asset_id,
                    "channel": ev.channel,
                    "sequence": ev.sequence,
                    "device_time_s": ev.device_time_s,
                    "status": st,
                    "synthetic_or_recorded": ev.synthetic_or_recorded,
                }
            )
        return {
            "total_input_events": len(events),
            "outcomes": outcomes,
            "per_asset_stats": {aid: dict(buf.stats) for aid, buf in self.buffers.items()},
            "actuation_commands_issued": 0,
        }

    def replay_jsonl_file(self, path: Path, *, speed: float = 0.0) -> dict[str, Any]:
        events: list[TelemetryEvent] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            d = json.loads(line)
            events.append(
                TelemetryEvent(
                    asset_id=str(d["asset_id"]),
                    channel=str(d["channel"]),
                    sequence=int(d["sequence"]),
                    device_time_s=float(d["device_time_s"]),
                    ingest_time_s=float(d.get("ingest_time_s", d["device_time_s"])),
                    value=None if d.get("value") is None else float(d["value"]),
                    unit=str(d["unit"]),
                    synthetic_or_recorded=str(d.get("synthetic_or_recorded", "recorded")),
                    quality_flags=tuple(d.get("quality_flags", ())),
                )
            )
        return self.replay_events(events, speed=speed)
