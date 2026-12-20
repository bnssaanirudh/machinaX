"""Advisory alert policy with persistence, debounce, hysteresis, and acknowledgement (C48, C77).

NEVER triggers physical equipment actuation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class AlertState:
    active: bool = False
    consecutive_fault: int = 0
    consecutive_healthy: int = 0
    total_alerts_raised: int = 0
    last_ack_cycle: int | None = None
    last_state_change_cycle: int | None = None


@dataclass
class AlertPolicy:
    """Persistence/debounce/hysteresis policy suppressing transient single-cycle false alarms."""

    enter_persistence: int = 3
    exit_persistence: int = 3
    debounce_cycles: int = 2
    optimal_labels: dict[str, str] = field(
        default_factory=lambda: {
            "cooler_condition": "100",
            "valve_condition": "100",
            "pump_leakage": "0",
            "hydraulic_accumulator": "130",
        }
    )

    def evaluate_sequence(
        self,
        records: list[dict[str, Any]],
        *,
        elapsed_hours: float | None = None,
    ) -> dict[str, Any]:
        """Run chronological alert state machine over ordered prediction records."""
        states = {c: AlertState() for c in self.optimal_labels}
        events: list[dict[str, Any]] = []
        false_alerts_on_optimal = 0
        total_raised = 0
        detection_delays: list[int] = []
        fault_start_idx: dict[str, int | None] = {c: None for c in self.optimal_labels}

        for idx, rec in enumerate(records):
            if bool(rec.get("abstain", False)):
                # Abstention does not clear active alarm and does not raise a false fault alarm
                continue
            for comp, opt_lbl in self.optimal_labels.items():
                st = states[comp]
                yp = str(rec["y_pred"][comp])
                yt = str(rec["y_true"][comp]) if "y_true" in rec else None
                is_pred_fault = yp != opt_lbl and yp != "UNKNOWN"
                is_true_fault = (yt is not None) and (yt != opt_lbl)

                if is_true_fault and fault_start_idx[comp] is None:
                    fault_start_idx[comp] = idx
                elif not is_true_fault:
                    fault_start_idx[comp] = None

                if is_pred_fault:
                    st.consecutive_fault += 1
                    st.consecutive_healthy = 0
                else:
                    st.consecutive_healthy += 1
                    st.consecutive_fault = 0

                can_transition = (
                    st.last_state_change_cycle is None
                    or (idx - st.last_state_change_cycle) >= self.debounce_cycles
                )
                if not st.active and st.consecutive_fault >= self.enter_persistence and can_transition:
                    st.active = True
                    st.total_alerts_raised += 1
                    st.last_state_change_cycle = idx
                    total_raised += 1
                    if yt is not None and not is_true_fault:
                        false_alerts_on_optimal += 1
                    start_c = fault_start_idx[comp]
                    if start_c is not None:
                        detection_delays.append(idx - start_c)
                    events.append(
                        {
                            "cycle_index": idx,
                            "sample_id": rec.get("sample_id"),
                            "component": comp,
                            "transition": "RAISE_ADVISORY",
                            "predicted": yp,
                            "actuation": False,
                        }
                    )
                elif st.active and st.consecutive_healthy >= self.exit_persistence and can_transition:
                    st.active = False
                    st.last_state_change_cycle = idx
                    events.append(
                        {
                            "cycle_index": idx,
                            "sample_id": rec.get("sample_id"),
                            "component": comp,
                            "transition": "CLEAR_ADVISORY",
                            "predicted": yp,
                            "actuation": False,
                        }
                    )

        n_cycles = max(1, len(records))
        return {
            "n_cycles": len(records),
            "enter_persistence": self.enter_persistence,
            "exit_persistence": self.exit_persistence,
            "debounce_cycles": self.debounce_cycles,
            "total_alerts_raised": total_raised,
            "false_alerts_on_optimal": false_alerts_on_optimal,
            "false_alerts_per_cycle": float(false_alerts_on_optimal / n_cycles),
            "false_alerts_per_recorded_hour": (
                float(false_alerts_on_optimal / elapsed_hours)
                if elapsed_hours is not None and elapsed_hours > 0
                else None
            ),
            "mean_transition_delay_cycles": (
                float(sum(detection_delays) / len(detection_delays)) if detection_delays else None
            ),
            "events": events,
            "actuation_enabled": False,
        }
