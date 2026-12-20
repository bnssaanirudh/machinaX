"""Digital-twin asset model strictly distinguishing measured vs simulated state (C144)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

StateOrigin = Literal["measured", "simulated"]


@dataclass
class ComponentState:
    name: str
    health_label: str
    confidence: float
    uncertainty_entropy: float
    state_origin: StateOrigin
    updated_at_s: float


@dataclass
class DigitalTwinAsset:
    tenant_id: str
    asset_id: str
    asset_type: str
    topology_edges: tuple[tuple[str, str, str], ...]  # (src_sensor, dst_component, relation)
    sensor_units: dict[str, str]
    components: dict[str, ComponentState] = field(default_factory=dict)
    maintenance_history: list[dict[str, Any]] = field(default_factory=list)
    active_model_id: str = "cnn1d_uci447@1.1.0"

    def apply_measured_diagnosis(
        self,
        *,
        labels: dict[str, str],
        probabilities: dict[str, dict[str, float]],
        uncertainty: dict[str, float],
        observed_until_s: float,
        model_id: str,
    ) -> None:
        self.active_model_id = model_id
        for comp, lbl in labels.items():
            conf = max(probabilities.get(comp, {"_": 0.0}).values(), default=0.0)
            self.components[comp] = ComponentState(
                name=comp,
                health_label=lbl,
                confidence=round(float(conf), 4),
                uncertainty_entropy=round(float(uncertainty.get(comp, 1.0)), 4),
                state_origin="measured",
                updated_at_s=observed_until_s,
            )

    def simulate_operating_condition(
        self,
        *,
        load_factor: float = 1.0,
        ambient_temp_delta_c: float = 0.0,
        sensor_dropout_ratio: float = 0.0,
    ) -> dict[str, Any]:
        """Deterministic what-if thermal/pressure stress projection (strictly labeled simulated)."""
        risk_idx = min(1.0, max(0.0, 0.35 * (load_factor - 0.8) + 0.015 * max(0.0, ambient_temp_delta_c) + 0.6 * sensor_dropout_ratio))
        advisory = "UNKNOWN" if sensor_dropout_ratio >= 0.5 else ("WATCH" if risk_idx > 0.45 else "NOMINAL_SIMULATED")
        return {
            "state_origin": "simulated",
            "measured": False,
            "inputs": {
                "load_factor": load_factor,
                "ambient_temp_delta_c": ambient_temp_delta_c,
                "sensor_dropout_ratio": sensor_dropout_ratio,
            },
            "projected_stress_index": round(risk_idx, 4),
            "simulated_advisory": advisory,
            "disclaimer": "Simulated operating-condition projection — NOT measured sensor data or physical forecast.",
        }

    def snapshot(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "asset_id": self.asset_id,
            "asset_type": self.asset_type,
            "active_model_id": self.active_model_id,
            "sensor_units": dict(self.sensor_units),
            "topology_edges": [
                {"source": s, "target": t, "relation": r} for s, t, r in self.topology_edges
            ],
            "components": {
                k: {
                    "health_label": v.health_label,
                    "confidence": v.confidence,
                    "uncertainty_entropy": v.uncertainty_entropy,
                    "state_origin": v.state_origin,
                    "updated_at_s": v.updated_at_s,
                }
                for k, v in self.components.items()
            },
            "maintenance_history": list(self.maintenance_history),
        }


def build_hydraulic_rig_twin(tenant_id: str, asset_id: str) -> DigitalTwinAsset:
    edges = (
        ("PS1", "valve_condition", "measures_line_pressure"),
        ("PS2", "valve_condition", "measures_line_pressure"),
        ("TS1", "cooler_condition", "measures_thermal_drop"),
        ("CE", "cooler_condition", "cooling_efficiency"),
        ("FS1", "pump_leakage", "measures_flow_rate"),
        ("EPS1", "pump_leakage", "measures_motor_power"),
        ("PS3", "hydraulic_accumulator", "accumulator_charge"),
        ("VS1", "hydraulic_accumulator", "vibration_proxy"),
    )
    units = {"PS1": "bar", "PS2": "bar", "PS3": "bar", "TS1": "C", "CE": "%", "FS1": "l/min", "EPS1": "W", "VS1": "mm/s"}
    return DigitalTwinAsset(tenant_id=tenant_id, asset_id=asset_id, asset_type="hydraulic_test_rig", topology_edges=edges, sensor_units=units)
