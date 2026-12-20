"""Hardened optional read-only MQTT telemetry adapter contract (C82).

Safety & security invariants:
- Strictly READ-ONLY: exposes NO publish/command/actuation methods.
- Rejects unexpected MQTT topics outside the explicit allowlist prefixes.
- Enforces TLS + authentication whenever ``local_loopback_test=False``.
- Validates JSON payload strictly (no NaN/Inf, known valid unit, asset isolation, size limit)
  and feeds validated ``TelemetryEvent`` objects into ``AssetStreamBuffer``.
- ``paho-mqtt`` is an optional extra (``pip install -e ".[industrial]"``); this contract
  is testable offline without any live broker or PLC.
- Simulated/unit-tested adapter paths are NOT physical PLC/hardware qualification.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Any

from machinasense.replay.gateway import AssetStreamBuffer, TelemetryEvent
from machinasense.schemas import VALID_UNITS


class MQTTContractError(ValueError):
    """Raised when MQTT config, topic, or telemetry payload violates read-only safety contracts."""


@dataclass(frozen=True)
class MQTTAdapterConfig:
    broker_host: str
    broker_port: int = 8883
    allowed_topic_prefixes: tuple[str, ...] = ("machinasense/readonly/",)
    use_tls: bool = True
    username: str | None = None
    password_env_var: str | None = None  # reference env var only — never store literal secrets!
    max_payload_bytes: int = 16 * 1024
    local_loopback_test: bool = False

    def validate(self) -> None:
        if not self.allowed_topic_prefixes:
            raise MQTTContractError("allowed_topic_prefixes must be non-empty")
        for pref in self.allowed_topic_prefixes:
            if "+" in pref or "#" in pref:
                raise MQTTContractError(f"Wildcard prefix rejected for security: '{pref}'")
        if not self.local_loopback_test:
            if not self.use_tls:
                raise MQTTContractError("Encrypted transport (use_tls=True) required outside local_loopback_test")
            if not self.username or not self.password_env_var:
                raise MQTTContractError("Authentication (username + password_env_var) required outside local_loopback_test")
        elif self.broker_host not in {"127.0.0.1", "localhost", "::1"}:
            raise MQTTContractError("local_loopback_test=True allowed strictly on loopback host")


@dataclass
class ReadOnlyMQTTAdapter:
    """Topic-allowlisted, read-only MQTT message validator feeding bounded per-asset buffers."""

    config: MQTTAdapterConfig
    expected_units: dict[str, str] = field(default_factory=dict)
    max_buffer_size: int = 128
    buffers: dict[str, AssetStreamBuffer] = field(default_factory=dict)
    rejected_count: int = 0
    accepted_count: int = 0
    rejection_reasons: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.config.validate()

    def _reject(self, reason: str) -> None:
        self.rejected_count += 1
        self.rejection_reasons[reason] = self.rejection_reasons.get(reason, 0) + 1
        raise MQTTContractError(reason)

    def is_topic_allowed(self, topic: str) -> bool:
        return any(topic.startswith(pref) for pref in self.config.allowed_topic_prefixes)

    def publish(self, *_args: Any, **_kwargs: Any) -> None:
        """Explicitly forbidden: adapter is strictly read-only."""
        raise PermissionError("ReadOnlyMQTTAdapter forbids publish/command/actuation calls")

    def handle_message(self, topic: str, payload_bytes: bytes, *, ingest_time_s: float) -> str:
        """Validate and ingest a single incoming MQTT telemetry message."""
        if not self.is_topic_allowed(topic):
            self._reject("UNEXPECTED_TOPIC")
        if len(payload_bytes) > self.config.max_payload_bytes:
            self._reject("PAYLOAD_TOO_LARGE")
        try:
            data = json.loads(
                payload_bytes.decode("utf-8"),
                parse_constant=lambda c: (_ for _ in ()).throw(ValueError(f"Non-finite JSON constant: {c}")),
            )
        except Exception as exc:
            self.rejected_count += 1
            self.rejection_reasons["INVALID_JSON"] = self.rejection_reasons.get("INVALID_JSON", 0) + 1
            raise MQTTContractError(f"INVALID_JSON: {exc}") from exc

        if not isinstance(data, dict):
            self._reject("PAYLOAD_NOT_OBJECT")

        required = {"asset_id", "channel", "sequence", "device_time_s", "unit"}
        missing = required - set(data.keys())
        if missing:
            self._reject(f"MISSING_FIELDS:{','.join(sorted(missing))}")

        unit = str(data["unit"])
        if unit not in VALID_UNITS:
            self._reject("INVALID_UNIT")

        val_raw = data.get("value")
        if val_raw is not None:
            if isinstance(val_raw, bool) or not isinstance(val_raw, (int, float)):
                self._reject("INVALID_VALUE_TYPE")
            val = float(val_raw)
            if not math.isfinite(val):
                self._reject("NON_FINITE_VALUE")
        else:
            val = None

        dt_raw = data["device_time_s"]
        if isinstance(dt_raw, bool) or not isinstance(dt_raw, (int, float)):
            self._reject("INVALID_DEVICE_TIME")
        dt = float(dt_raw)
        if not math.isfinite(dt) or dt < 0.0:
            self._reject("INVALID_DEVICE_TIME")

        seq_raw = data["sequence"]
        if isinstance(seq_raw, bool) or not isinstance(seq_raw, int) or seq_raw < 0:
            self._reject("INVALID_SEQUENCE")

        asset_id = str(data["asset_id"])
        channel = str(data["channel"])
        ev = TelemetryEvent(
            asset_id=asset_id,
            channel=channel,
            sequence=seq_raw,
            device_time_s=dt,
            ingest_time_s=float(ingest_time_s),
            value=val,
            unit=unit,
            synthetic_or_recorded=str(data.get("synthetic_or_recorded", "simulated_mqtt")),
            quality_flags=tuple(str(f) for f in data.get("quality_flags", ())),
        )
        buf = self.buffers.setdefault(
            asset_id,
            AssetStreamBuffer(asset_id=asset_id, max_size=self.max_buffer_size, expected_units=self.expected_units),
        )
        try:
            status = buf.ingest(ev)
        except ValueError as exc:
            self.rejected_count += 1
            self.rejection_reasons["BUFFER_CONTRACT_ERROR"] = self.rejection_reasons.get("BUFFER_CONTRACT_ERROR", 0) + 1
            raise MQTTContractError(str(exc)) from exc
        self.accepted_count += 1
        return status
