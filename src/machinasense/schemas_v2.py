"""Versioned v2 industrial telemetry & platform contracts (C105, C134, C144, C146).

Preserves all v1 contracts in ``machinasense.schemas`` intact.
"""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from machinasense.schemas import VALID_UNITS

SourceProtocol = Literal["mqtt", "opcua", "csv", "json", "replay", "simulated"]
AcquisitionTypeV2 = Literal[
    "real_lab_rig",
    "real_field_device",
    "synthetic_fixture",
    "simulated_trajectory",
    "simulated_mqtt",
    "simulated_opcua",
    "simulated_fleet",
]


class TelemetryEnvelopeV2(BaseModel):
    """Unified read-only telemetry envelope normalized across MQTT, OPC-UA, CSV, JSON, and replay."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["2.0.0"] = "2.0.0"
    tenant_id: str = Field(default="default", min_length=1, max_length=64)
    asset_id: str = Field(min_length=1, max_length=128)
    sensor_id: str = Field(min_length=1, max_length=64)
    source_protocol: SourceProtocol
    acquisition_type: AcquisitionTypeV2
    sequence: int = Field(ge=0)
    device_time_s: float = Field(ge=0.0)
    ingest_time_s: float = Field(ge=0.0)
    unit: str = Field(min_length=1, max_length=24)
    value: float | None = None
    quality_flags: tuple[str, ...] = ()
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("unit")
    @classmethod
    def check_unit(cls, v: str) -> str:
        if v not in VALID_UNITS:
            raise ValueError(f"Unsupported engineering unit '{v}'")
        return v

    @field_validator("value", "device_time_s", "ingest_time_s")
    @classmethod
    def check_finite(cls, v: float | None) -> float | None:
        if v is not None and not math.isfinite(v):
            raise ValueError("Non-finite float (NaN/Inf) forbidden in TelemetryEnvelopeV2; use null + quality flag")
        return v

    def event_key(self) -> str:
        """Deterministic idempotency key scoped by tenant, asset, sensor, and sequence."""
        return f"{self.tenant_id}:{self.asset_id}:{self.sensor_id}:{self.sequence}"


def normalize_to_envelope_v2(
    raw: dict[str, Any],
    *,
    source_protocol: SourceProtocol,
    default_tenant: str = "default",
    default_acquisition: AcquisitionTypeV2 = "synthetic_fixture",
    ingest_time_s: float | None = None,
) -> TelemetryEnvelopeV2:
    """Normalize heterogeneous MQTT / OPC-UA / CSV / JSON / replay rows into TelemetryEnvelopeV2."""
    sensor = raw.get("sensor_id") or raw.get("channel") or raw.get("node_id")
    if not sensor:
        raise ValueError("Missing sensor identifier ('sensor_id', 'channel', or 'node_id')")
    asset = raw.get("asset_id") or raw.get("device_id") or raw.get("machine_id")
    if not asset:
        raise ValueError("Missing asset identifier ('asset_id', 'device_id', or 'machine_id')")
    val_raw = raw.get("value")
    if isinstance(val_raw, bool):
        raise ValueError("Boolean value rejected; expected numeric or null")
    val: float | None
    if val_raw is None or (isinstance(val_raw, str) and val_raw.strip() == ""):
        val = None
    else:
        val = float(val_raw)
    seq_raw = raw.get("sequence", raw.get("seq"))
    if isinstance(seq_raw, bool) or seq_raw is None:
        raise ValueError("Missing or invalid integer 'sequence'")
    if isinstance(seq_raw, float) and not seq_raw.is_integer():
        raise ValueError("Non-integer sequence number rejected")
    seq = int(seq_raw)
    dt_raw = raw.get("device_time_s", raw.get("timestamp_s", raw.get("ts")))
    if isinstance(dt_raw, bool) or dt_raw is None:
        raise ValueError("Missing or invalid 'device_time_s'")
    dt = float(dt_raw)
    ing_raw = ingest_time_s if ingest_time_s is not None else raw.get("ingest_time_s", dt)
    if isinstance(ing_raw, bool):
        raise ValueError("Boolean ingest_time_s rejected")
    ing = float(ing_raw)
    flags_raw = raw.get("quality_flags", raw.get("flags", ()))
    if isinstance(flags_raw, str):
        flags = tuple(f.strip() for f in flags_raw.split(",") if f.strip())
    else:
        flags = tuple(str(f) for f in flags_raw)
    if val is None and "MISSING_VALUE" not in flags:
        flags = (*flags, "MISSING_VALUE")
    acq = raw.get("acquisition_type") or raw.get("synthetic_or_recorded") or default_acquisition
    if acq == "recorded":
        acq = "real_lab_rig"
    elif acq == "synthetic":
        acq = "synthetic_fixture"
    return TelemetryEnvelopeV2(
        tenant_id=str(raw.get("tenant_id", default_tenant)),
        asset_id=str(asset),
        sensor_id=str(sensor),
        source_protocol=source_protocol,
        acquisition_type=acq,
        sequence=seq,
        device_time_s=dt,
        ingest_time_s=ing,
        unit=str(raw.get("unit", "")),
        value=val,
        quality_flags=flags,
        metadata=dict(raw.get("metadata", {})),
    )
