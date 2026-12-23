"""MachinaSense-X Advanced Reliability Lab (Phase XVII, C161-C170).

Provides deterministic labeled fault-injection evaluation, selective risk-coverage stress
metrics, train-reference drift monitoring, and shadow-mode parity checking. All perturbations
are explicitly flagged synthetic_perturbation=True and never overwrite real evidence.
"""

from machinasense.reliability.drift import compute_channel_drift
from machinasense.reliability.fault_lab import (
    FAULT_MODES,
    FaultInjectionSpec,
    FaultMode,
    apply_fault_injection,
    compute_risk_coverage_metrics,
    run_reliability_lab_sweep,
)
from machinasense.reliability.shadow import compare_shadow_predictions

__all__ = [
    "FAULT_MODES",
    "FaultInjectionSpec",
    "FaultMode",
    "apply_fault_injection",
    "compare_shadow_predictions",
    "compute_channel_drift",
    "compute_risk_coverage_metrics",
    "run_reliability_lab_sweep",
]
