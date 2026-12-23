"""Unified reliability-aware diagnostic decision policy (C171).

Integrates sensor quality (missingness, clipping, flatlines), calibrated confidence,
predictive entropy, and train-reference covariate drift into a single explicit advisory
decision: NORMAL | WATCH | DEGRADED | UNKNOWN.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

PolicyState = Literal["NORMAL", "WATCH", "DEGRADED", "UNKNOWN"]


@dataclass(frozen=True)
class ReliabilityPolicyDecision:
    state: PolicyState
    abstain: bool
    reason_codes: list[str]
    policy_version: str
    drift_status: str
    max_abs_z_shift: float
    mean_entropy: float
    joint_min_confidence: float
    mean_valid_fraction: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "abstain": self.abstain,
            "reason_codes": list(self.reason_codes),
            "policy_version": self.policy_version,
            "drift_status": self.drift_status,
            "max_abs_z_shift": round(self.max_abs_z_shift, 4),
            "mean_entropy": round(self.mean_entropy, 4),
            "joint_min_confidence": round(self.joint_min_confidence, 4),
            "mean_valid_fraction": round(self.mean_valid_fraction, 4),
            "drift_is_physical_fault": False,
        }


class ReliabilityAwarePolicy:
    """Explicit drift- and quality-aware selective advisory policy (never treats drift as a fault)."""

    def __init__(
        self,
        *,
        min_confidence: float = 0.45,
        min_valid_fraction: float = 0.35,
        max_flagged_ratio: float = 0.50,
        max_entropy: float = 0.85,
        drift_watch_z: float = 1.5,
        drift_abstain_z: float = 3.0,
        enable_drift_gate: bool = True,
        version: str = "reliability_policy_v2",
    ) -> None:
        self.min_confidence = min_confidence
        self.min_valid_fraction = min_valid_fraction
        self.max_flagged_ratio = max_flagged_ratio
        self.max_entropy = max_entropy
        self.drift_watch_z = drift_watch_z
        self.drift_abstain_z = drift_abstain_z
        self.enable_drift_gate = enable_drift_gate
        self.version = version

    def evaluate(
        self,
        *,
        predicted_labels: dict[str, str],
        joint_min_confidence: float,
        uncertainty: dict[str, float],
        quality_summary: dict[str, Any],
        drift_report: dict[str, Any] | None = None,
    ) -> ReliabilityPolicyDecision:
        reasons: list[str] = []
        all_missing = bool(quality_summary.get("all_missing", False))
        valid_frac = float(quality_summary.get("mean_valid_fraction", 0.0))
        n_total = max(1, int(quality_summary.get("n_channels_total", 17)))
        n_flagged = int(quality_summary.get("n_channels_flagged", 0))
        flagged_ratio = n_flagged / n_total
        mean_ent = float(sum(uncertainty.values()) / max(1, len(uncertainty)))
        max_z = float((drift_report or {}).get("max_abs_z_shift", 0.0))
        drift_status = str((drift_report or {}).get("status", "NOT_EVALUATED"))
        n_shifted = int((drift_report or {}).get("n_shifted_channels", 0))

        # Hard quality / missingness abstention
        if all_missing:
            reasons.append("ALL_SENSORS_MISSING")
        if valid_frac < self.min_valid_fraction:
            reasons.append("LOW_SENSOR_VALIDITY")
        if flagged_ratio > self.max_flagged_ratio:
            reasons.append("EXCESSIVE_SENSOR_QUALITY_FLAGS")
        if joint_min_confidence < self.min_confidence:
            reasons.append("LOW_CALIBRATED_CONFIDENCE")
        if mean_ent > self.max_entropy:
            reasons.append("HIGH_PREDICTIVE_ENTROPY")

        # Explicit covariate drift integration (closes G17 OOD noise/bias blind spot!)
        drift_abstain = False
        drift_watch = False
        if self.enable_drift_gate and drift_report is not None:
            if max_z >= self.drift_abstain_z or n_shifted >= 3:
                reasons.append("COVARIATE_DRIFT_OUT_OF_DOMAIN")
                drift_abstain = True
            elif max_z >= self.drift_watch_z or drift_status == "WATCH":
                reasons.append("COVARIATE_DRIFT_WATCH")
                drift_watch = True

        hard_abstain = (
            all_missing
            or valid_frac < self.min_valid_fraction
            or flagged_ratio > self.max_flagged_ratio
            or joint_min_confidence < self.min_confidence
            or mean_ent > self.max_entropy
            or drift_abstain
        )
        if hard_abstain:
            return ReliabilityPolicyDecision(
                state="UNKNOWN",
                abstain=True,
                reason_codes=reasons,
                policy_version=self.version,
                drift_status=drift_status,
                max_abs_z_shift=max_z,
                mean_entropy=mean_ent,
                joint_min_confidence=joint_min_confidence,
                mean_valid_fraction=valid_frac,
            )

        non_opt = (
            predicted_labels.get("cooler_condition") not in ("100", "UNKNOWN", None)
            or predicted_labels.get("valve_condition") not in ("100", "UNKNOWN", None)
            or predicted_labels.get("pump_leakage") not in ("0", "UNKNOWN", None)
        )
        if non_opt:
            state: PolicyState = "WATCH" if (drift_watch or joint_min_confidence < 0.85) else "DEGRADED"
            reasons.append("COMPONENT_DEVIATION_ADVISORY")
        elif drift_watch or n_flagged > 0:
            state = "WATCH"
        else:
            state = "NORMAL"

        return ReliabilityPolicyDecision(
            state=state,
            abstain=False,
            reason_codes=reasons,
            policy_version=self.version,
            drift_status=drift_status,
            max_abs_z_shift=max_z,
            mean_entropy=mean_ent,
            joint_min_confidence=joint_min_confidence,
            mean_valid_fraction=valid_frac,
        )
