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
        noise_sigma_factor: float = 0.0,
        bias_shift_sigma: float = 0.0,
        network_interruption: bool = False,
        operating_shift_pct: float = 0.0,
    ) -> dict[str, Any]:
        """Deterministic side-by-side counterfactual projection (strictly labeled simulated; never overwrites measured)."""
        base_risk = 0.07  # nominal healthy baseline stress index
        scenario_risk = min(
            1.0,
            max(
                0.0,
                0.35 * max(0.0, load_factor - 0.8)
                + 0.015 * max(0.0, ambient_temp_delta_c)
                + 0.60 * max(0.0, sensor_dropout_ratio)
                + 0.25 * max(0.0, noise_sigma_factor)
                + 0.20 * max(0.0, abs(bias_shift_sigma)) / 3.0
                + 0.30 * (1.0 if network_interruption else 0.0)
                + 0.20 * max(0.0, abs(operating_shift_pct)) / 100.0,
            ),
        )
        if network_interruption or sensor_dropout_ratio >= 0.5 or abs(bias_shift_sigma) >= 3.0:
            advisory = "UNKNOWN"
        elif scenario_risk > 0.65:
            advisory = "DEGRADED_SIMULATED"
        elif scenario_risk > 0.35:
            advisory = "WATCH"
        else:
            advisory = "NOMINAL_SIMULATED"
        return {
            "state_origin": "simulated",
            "measured": False,
            "validated_physical_forecast": False,
            "inputs": {
                "load_factor": load_factor,
                "ambient_temp_delta_c": ambient_temp_delta_c,
                "sensor_dropout_ratio": sensor_dropout_ratio,
                "noise_sigma_factor": noise_sigma_factor,
                "bias_shift_sigma": bias_shift_sigma,
                "network_interruption": network_interruption,
                "operating_shift_pct": operating_shift_pct,
            },
            "baseline": {
                "projected_stress_index": round(base_risk, 4),
                "simulated_advisory": "NOMINAL_SIMULATED",
                "effective_valid_fraction": 1.0,
            },
            "scenario": {
                "projected_stress_index": round(scenario_risk, 4),
                "delta_stress": round(scenario_risk - base_risk, 4),
                "simulated_advisory": advisory,
                "effective_valid_fraction": round(0.0 if network_interruption else max(0.0, 1.0 - sensor_dropout_ratio), 4),
            },
            "projected_stress_index": round(scenario_risk, 4),
            "simulated_advisory": advisory,
            "disclaimer": "Heuristic simulated counterfactual projection — NOT measured sensor data, model inference, or validated physical forecast.",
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

    def restore_from_state(self, state_dict: dict[str, Any]) -> None:
        self.active_model_id = str(state_dict.get("active_model_id", self.active_model_id))
        comps = state_dict.get("components", {})
        for cname, cd in comps.items():
            self.components[cname] = ComponentState(
                name=cname,
                health_label=str(cd.get("health_label", "UNKNOWN")),
                confidence=float(cd.get("confidence", 0.0)),
                uncertainty_entropy=float(cd.get("uncertainty_entropy", 1.0)),
                state_origin="measured" if cd.get("state_origin") == "measured" else "simulated",
                updated_at_s=float(cd.get("updated_at_s", 0.0)),
            )
        if isinstance(state_dict.get("maintenance_history"), list):
            self.maintenance_history = list(state_dict["maintenance_history"])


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
