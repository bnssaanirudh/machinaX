"""Configurable simulated industrial fleet for software testing ONLY (C145).

Outputs are strictly labeled ``acquisition_type='simulated_fleet'`` and NEVER used to claim
real-world predictive validity.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np

from machinasense.schemas_v2 import TelemetryEnvelopeV2

ScenarioMode = Literal["normal", "sensor_failure", "degradation_ramp", "network_outage", "distribution_shift"]


@dataclass(frozen=True)
class FleetSimConfig:
    tenant_id: str = "demo_org"
    n_assets: int = 4
    n_steps: int = 60
    seed: int = 42
    scenario: ScenarioMode = "normal"
    base_time_s: float = 1_700_000_000.0


def simulate_fleet_telemetry(cfg: FleetSimConfig) -> list[TelemetryEnvelopeV2]:
    """Generate deterministic multi-asset simulated telemetry streams."""
    rng = np.random.default_rng(cfg.seed)
    sensors = [("PS1", "bar", 160.0, 2.5), ("TS1", "C", 45.0, 0.8), ("FS1", "l/min", 6.5, 0.3), ("VS1", "mm/s", 0.6, 0.08)]
    out: list[TelemetryEnvelopeV2] = []
    for a_idx in range(cfg.n_assets):
        asset_id = f"sim_rig_{a_idx + 1}"
        seq = 0
        for step in range(cfg.n_steps):
            frac = step / max(1, cfg.n_steps - 1)
            # Simulate dropped packets during outage window
            if cfg.scenario == "network_outage" and 0.4 <= frac <= 0.65:
                continue
            for s_name, unit, base, sigma in sensors:
                seq += 1
                val: float | None = float(base + rng.normal(0.0, sigma))
                flags: list[str] = ["SYNTHETIC_SIMULATION"]
                if cfg.scenario == "sensor_failure" and s_name in {"PS1", "FS1"} and frac >= 0.5:
                    val = None
                    flags.append("MISSING_SENSOR_FAULT")
                elif cfg.scenario == "degradation_ramp" and s_name == "VS1":
                    val = float(base + 2.8 * (frac**2) + rng.normal(0.0, sigma))
                    if frac >= 0.6:
                        flags.append("SIMULATED_DEGRADATION")
                elif cfg.scenario == "distribution_shift":
                    val = float((val or 0.0) + 3.5 * sigma)
                    flags.append("SIMULATED_COVARIATE_SHIFT")
                dt = cfg.base_time_s + float(step * 60)
                out.append(
                    TelemetryEnvelopeV2(
                        tenant_id=cfg.tenant_id,
                        asset_id=asset_id,
                        sensor_id=s_name,
                        source_protocol="simulated",
                        acquisition_type="simulated_fleet",
                        sequence=seq,
                        device_time_s=dt,
                        ingest_time_s=dt + 0.1,
                        unit=unit,
                        value=val,
                        quality_flags=tuple(flags),
                        metadata={"scenario": cfg.scenario},
                    )
                )
    return out
