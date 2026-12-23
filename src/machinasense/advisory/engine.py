"""Deterministic, evidence-grounded maintenance advisory engine (C178).

Never generates unsupported causal root causes, autonomous repair orders, or safety guarantees.
Requires human review before any CMMS export. Optionally allows downstream summarization of
already-verified structured facts, never letting an LLM decide policy state.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from machinasense.hashing import sha256_canonical

_COMPONENT_INSPECTIONS: dict[str, list[str]] = {
    "cooler_condition": [
        "Inspect cooler heat-exchanger airflow/coolant flow and verify TS1/CE sensor calibration.",
        "Compare ambient temperature against baseline operating envelope before scheduling teardown.",
    ],
    "valve_condition": [
        "Review pressure-line response traces (PS1/PS2) and verify valve coil/spool stickiness offline.",
        "Confirm sensor tubing is unobstructed before assuming mechanical valve degradation.",
    ],
    "pump_leakage": [
        "Check external hydraulic seals, flow rate (FS1), and motor power draw (EPS1) during safe inspection.",
        "Correlate suspected leakage with manual fluid-level verification.",
    ],
    "hydraulic_accumulator": [
        "Verify accumulator pre-charge pressure per OEM maintenance manual during locked-out inspection.",
        "Cross-check PS3 pressure ripple and VS1 vibration readings for mounting looseness.",
    ],
}


def build_maintenance_advisory(
    *,
    tenant_id: str,
    asset_id: str,
    asset_status: str,
    diagnostic: dict[str, Any] | None,
    reliability_policy: dict[str, Any] | None,
    alerts: list[dict[str, Any]] | None = None,
    prognostic_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a structured, deterministic, SHA-256-sealed advisory from real evidence only."""
    rec = (diagnostic or {}).get("record", {}) if diagnostic else {}
    attr = (diagnostic or {}).get("attribution") if diagnostic else None
    pol_state = str((reliability_policy or {}).get("state", asset_status or "UNKNOWN"))
    reasons = list((reliability_policy or {}).get("reason_codes", rec.get("reason_codes", [])))
    pred_labels = dict(rec.get("predicted_labels", {}))
    uncertainty = dict(rec.get("uncertainty", {}))
    quality = dict(rec.get("quality", {}))
    open_alerts = [a for a in (alerts or []) if str(a.get("state")) == "OPEN"]

    inspections: list[str] = []
    if pol_state == "UNKNOWN":
        severity = "UNKNOWN"
        inspections.append("Restore/verify missing, clipped, or drifted sensor channels before relying on model outputs.")
        inspections.append("Perform standard operator visual check; automated diagnosis abstained due to insufficient or OOD evidence.")
        if "COVARIATE_DRIFT_OUT_OF_DOMAIN" in reasons:
            inspections.append("Investigate operating-condition shift or sensor recalibration (drift is NOT proof of physical fault).")
    elif pol_state == "DEGRADED":
        severity = "HIGH"
    elif pol_state == "WATCH":
        severity = "WATCH"
    else:
        severity = "INFO"

    if pol_state != "UNKNOWN":
        non_opt_comps = []
        if pred_labels.get("cooler_condition") not in ("100", "UNKNOWN", None):
            non_opt_comps.append("cooler_condition")
        if pred_labels.get("valve_condition") not in ("100", "UNKNOWN", None):
            non_opt_comps.append("valve_condition")
        if pred_labels.get("pump_leakage") not in ("0", "UNKNOWN", None):
            non_opt_comps.append("pump_leakage")
        if pred_labels.get("hydraulic_accumulator") not in ("130", "UNKNOWN", None):
            non_opt_comps.append("hydraulic_accumulator")
        for comp in non_opt_comps:
            inspections.extend(_COMPONENT_INSPECTIONS.get(comp, []))
        if not non_opt_comps:
            inspections.append("Continue routine condition monitoring; no component deviation flagged on the last completed cycle.")

    top_sensors = [
        {"sensor": s["sensor"], "normalized_weight": s["normalized_weight"]}
        for s in (attr or {}).get("sensors", [])[:4]
        if float(s.get("normalized_weight", 0.0)) > 0.0
    ]

    supporting_refs = {
        "diagnostic_id": (diagnostic or {}).get("diagnostic_id"),
        "record_digest": rec.get("record_digest"),
        "model_id": rec.get("model_id"),
        "model_hash": rec.get("model_hash"),
        "acquisition_type": (diagnostic or {}).get("acquisition_type"),
        "open_alert_ids": [a.get("alert_id") for a in open_alerts[:10]],
        "top_occlusion_sensors_non_causal": top_sensors,
        "prognostic_note": (prognostic_summary or {}).get("note") if prognostic_summary else "No eligible longitudinal RUL data attached to this hydraulic asset.",
    }

    advisory: dict[str, Any] = {
        "schema_version": "1.0.0",
        "generated_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "tenant_id": tenant_id,
        "asset_id": asset_id,
        "policy_state": pol_state,
        "advisory_severity": severity,
        "reason_codes": reasons,
        "recommended_inspection_steps": inspections,
        "supporting_references": supporting_refs,
        "uncertainty": {
            "joint_min_confidence": quality.get("joint_min_confidence"),
            "mean_valid_fraction": quality.get("mean_valid_fraction"),
            "per_component_entropy": uncertainty,
        },
        "human_review_required": True,
        "advisory_only": True,
        "actuation_enabled": False,
        "auto_work_order_created": False,
        "causal_claim": False,
        "limitations": [
            "Cycle-end hydraulic diagnosis reflects a completed 60s window and is NOT early warning.",
            "Occlusion weights indicate associative sensitivity, NOT proven physical root-cause causality.",
            "Not safety-certified and not validated on an industrial field fleet; human engineering review required.",
        ],
    }
    advisory["advisory_digest"] = sha256_canonical(advisory)
    return advisory
