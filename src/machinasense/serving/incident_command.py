"""Core pure logic for the MachinaSense-X Incident Command Center (MX-H03..MX-H10).

Strictly reuses real DiagnosticService / PredictionRecord outputs, immutable evaluation
artifacts, deterministic local rule-based Q&A (zero external LLM calls), and safe
HTML-escaped printable reporting with independent canonical SHA-256 report digests.
"""

from __future__ import annotations

import html
import json
import math
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from machinasense.hashing import sha256_canonical

SCENARIO_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "scenario_id": "baseline_clean",
        "title": "Baseline Reference Window",
        "description": "Clean 60-second held-out UCI 447 lab-rig cycle (or labeled synthetic fallback when raw archive is absent).",
        "mode": "clean",
        "default_severity": 0.0,
        "default_seed": 42,
        "provenance_note": "Recorded lab-rig cycle (or explicit synthetic fixture offline); never live plant telemetry.",
        "expected_behavior": "Runs real verified model bundle and records baseline confidence, validity, and sealed digest.",
    },
    {
        "scenario_id": "sensor_dropout_6ch",
        "title": "Partial Sensor Dropout (6 Channels)",
        "description": "Masks 6 hydraulic channels (PS1, PS2, PS3, TS1, VS1, FS1) deterministically while preserving remaining readings.",
        "mode": "drop_6ch",
        "default_severity": 0.35,
        "default_seed": 42,
        "provenance_note": "Deterministic synthetic corruption applied to a copy of the baseline window; never overwrites measured history.",
        "expected_behavior": "Lowers valid sensor fraction and tests whether the selective gate abstains with explicit reason codes.",
    },
    {
        "scenario_id": "all_sensors_missing",
        "title": "Total Sensor Loss (All Missing)",
        "description": "Masks all 17 hydraulic sensor channels to represent complete telemetry loss or disconnected DAQ.",
        "mode": "all_missing",
        "default_severity": 1.0,
        "default_seed": 42,
        "provenance_note": "Deterministic synthetic total-loss fault injection.",
        "expected_behavior": "Must return deliberate UNKNOWN abstention with ALL_SENSORS_MISSING; forced comparator marked not computable.",
    },
    {
        "scenario_id": "gradual_drift_noise",
        "title": "Sensor Drift & Gaussian Noise",
        "description": "Applies bounded deterministic Gaussian noise + linear ramp bias across channels to mimic calibration drift.",
        "mode": "bias_drift_noise",
        "default_severity": 0.65,
        "default_seed": 42,
        "provenance_note": "Deterministic synthetic perturbation; not a measured physical degradation label.",
        "expected_behavior": "Evaluates uncertainty, drift flags, and selective abstention under noisy shifted observations.",
    },
)

SCENARIO_BY_ID: dict[str, dict[str, Any]] = {s["scenario_id"]: s for s in SCENARIO_CATALOG}
_SAFE_FILE_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def sanitize_filename(raw: str, suffix: str) -> str:
    cleaned = _SAFE_FILE_RE.sub("_", raw.strip()).strip("._-") or "incident_report"
    return f"{cleaned[:64]}{suffix}"


def derive_operator_action(record: dict[str, Any]) -> str:
    """Return a concise, human-in-the-loop next-step advisory (no actuation, no fake dollar ROI)."""
    abstain = bool(record.get("abstain", False))
    reasons = set(record.get("reason_codes") or [])
    if "ALL_SENSORS_MISSING" in reasons:
        return "2:00 AM action: Pause automated interpretation and inspect DAQ power/cabling — zero wasted part swaps."
    if "LOW_SENSOR_VALIDITY" in reasons or "EXCESSIVE_SENSOR_QUALITY_FLAGS" in reasons:
        return "2:00 AM action: Verify the dropped/clipped channels in 03 Sensor Explorer before scheduling maintenance."
    if any("DRIFT" in r or "SHIFT" in r for r in reasons):
        return "2:00 AM action: Flag asset for calibration review under shifted operating regime; do not treat drift as confirmed fault."
    if abstain:
        return "2:00 AM action: Confidence fell below the selective gate — escalate to human engineer review with sealed digest."
    return "2:00 AM action: Quality and confidence gates passed — review predicted component condition & schedule human inspection."


def compute_forced_vs_selective(record: dict[str, Any]) -> dict[str, Any]:
    """Compare counterfactual unguarded argmax vs real selective abstention on the SAME record.

    Never manufactures probabilities for all-missing or non-finite inputs.
    """
    quality = record.get("quality") or {}
    valid_frac = float(quality.get("mean_valid_fraction", 0.0))
    comp_probs: dict[str, dict[str, float]] = record.get("component_probabilities") or {}
    pred_labels: dict[str, str] = record.get("predicted_labels") or {}
    uncertainty: dict[str, float] = record.get("uncertainty") or {}
    abstain = bool(record.get("abstain", False))
    reason_codes = list(record.get("reason_codes") or [])
    ev = record.get("evidence") or {}

    if valid_frac <= 0.0 or not comp_probs:
        return {
            "computable": False,
            "not_computable_reason": "INSUFFICIENT_VALID_SENSORS" if valid_frac <= 0.0 else "MISSING_PROBABILITIES",
            "same_input_digest": str(ev.get("input_manifest_hash", "")),
            "model_id": str(record.get("model_id", "")),
            "registry_generation": ev.get("registry_generation"),
            "valid_fraction": round(valid_frac, 4),
            "selective_abstain": abstain,
            "selective_labels": pred_labels,
            "selective_reason_codes": reason_codes,
            "forced_labels": {},
            "forced_note": "Counterfactual forced prediction is not computable because all sensor channels are missing or invalid.",
            "operator_action": derive_operator_action(record),
            "disagreement_components": [],
            "disclaimer": "Demo analytical comparator only — NOT an alternate production or advisory policy.",
        }

    forced_labels: dict[str, str] = {}
    forced_confs: dict[str, float] = {}
    disagreements: list[str] = []
    for comp, probs in comp_probs.items():
        if not probs or not all(isinstance(v, (int, float)) and math.isfinite(float(v)) for v in probs.values()):
            return {
                "computable": False,
                "not_computable_reason": "NON_FINITE_PROBABILITIES",
                "same_input_digest": str(ev.get("input_manifest_hash", "")),
                "model_id": str(record.get("model_id", "")),
                "registry_generation": ev.get("registry_generation"),
                "valid_fraction": round(valid_frac, 4),
                "selective_abstain": abstain,
                "selective_labels": pred_labels,
                "selective_reason_codes": reason_codes,
                "forced_labels": {},
                "forced_note": f"Non-finite probability encountered for {comp}; forced argmax withheld.",
                "operator_action": derive_operator_action(record),
                "disagreement_components": [],
                "disclaimer": "Demo analytical comparator only — NOT an alternate production or advisory policy.",
            }
        top_lbl, top_p = max(probs.items(), key=lambda kv: float(kv[1]))
        forced_labels[comp] = str(top_lbl)
        forced_confs[comp] = round(float(top_p), 4)
        if pred_labels.get(comp) != str(top_lbl):
            disagreements.append(comp)

    return {
        "computable": True,
        "not_computable_reason": None,
        "same_input_digest": str(ev.get("input_manifest_hash", "")),
        "model_id": str(record.get("model_id", "")),
        "registry_generation": ev.get("registry_generation"),
        "valid_fraction": round(valid_frac, 4),
        "joint_min_confidence": round(float(quality.get("joint_min_confidence", 0.0)), 4),
        "selective_abstain": abstain,
        "selective_labels": pred_labels,
        "selective_reason_codes": reason_codes,
        "forced_labels": forced_labels,
        "forced_confidences": forced_confs,
        "component_uncertainty": {k: round(float(v), 4) for k, v in uncertainty.items()},
        "disagreement_components": disagreements,
        "forced_note": (
            f"Counterfactual unguarded argmax differs from selective decision on {len(disagreements)} component(s) "
            f"({', '.join(disagreements)}) because quality/confidence gating triggered abstention."
            if disagreements
            else "Forced argmax and selective decision agree on this window."
        ),
        "operator_action": derive_operator_action(record),
        "disclaimer": (
            "Demo analytical comparator only — NOT an alternate production policy. "
            "Abstention lowers coverage to guard against unreliable inputs; it does not prove higher total accuracy."
        ),
    }


def compute_report_digest(report: dict[str, Any]) -> str:
    """Canonical SHA-256 digest of an exported report, excluding self-referential hash fields."""
    payload = {k: v for k, v in report.items() if k != "report_digest"}
    return sha256_canonical(payload)


def verify_report_digest(report: dict[str, Any]) -> bool:
    expected = str(report.get("report_digest", ""))
    if not expected:
        return False
    return compute_report_digest(report) == expected


def load_research_explorer_data(root: Path = Path(".")) -> dict[str, Any]:
    """Load and validate immutable guarded 5-fold ensemble evaluation artifacts (MX-H09)."""
    ens_path = root / "artifacts" / "qualification" / "ensemble_guarded.json"
    if not ens_path.is_file():
        return {
            "available": False,
            "reason": "artifacts/qualification/ensemble_guarded.json not found in checkout",
            "policies": [],
            "folds": [],
        }
    raw = json.loads(ens_path.read_text(encoding="utf-8"))
    total = int(raw.get("cycles", 0))
    if total <= 0:
        return {"available": False, "reason": "Invalid cycle denominator in ensemble_guarded.json", "policies": [], "folds": []}

    exp = raw.get("exploratory") or {}
    f080 = raw.get("exploratory_floor_080") or {}
    policies = [
        {
            "id": "reference_cal",
            "label": "Calibration-selected reference",
            "accepted": int(raw["accepted"]),
            "rejected": total - int(raw["accepted"]),
            "total": total,
            "errors": int(raw["errors"]),
            "coverage": round(float(raw["coverage"]), 6),
            "accepted_error": round(float(raw["risk"]), 6),
            "min_fold_coverage": round(min(float(f["cov_at_cal5"]) for f in raw.get("folds", [])), 6) if raw.get("folds") else None,
            "worst_fold_error": round(max(float(f["err_at_cal5"]) for f in raw.get("folds", []) if f.get("err_at_cal5") is not None), 6) if raw.get("folds") else None,
            "qualification": "Reference guarded recipe (unmet 5% risk target)",
            "promoted": False,
        },
        {
            "id": "lr_xgb_agreement",
            "label": "LR and XGB agree (all 4 comp)",
            "accepted": int(exp["lr_xgb_agreement"]["accepted"]),
            "rejected": total - int(exp["lr_xgb_agreement"]["accepted"]),
            "total": total,
            "errors": int(exp["lr_xgb_agreement"]["errors"]),
            "coverage": round(float(exp["lr_xgb_agreement"]["coverage"]), 6),
            "accepted_error": round(float(exp["lr_xgb_agreement"]["risk"]), 6),
            "min_fold_coverage": round(float(exp["lr_xgb_agreement"]["minimum_fold_coverage"]), 6),
            "worst_fold_error": round(float(exp["lr_xgb_agreement"]["worst_fold_risk"]), 6),
            "qualification": "Exploratory — not promoted",
            "promoted": False,
        },
        {
            "id": "floor_070",
            "label": "Confidence ≥ 0.70 (post-hoc)",
            "accepted": int(exp["floor_070"]["accepted"]),
            "rejected": total - int(exp["floor_070"]["accepted"]),
            "total": total,
            "errors": int(exp["floor_070"]["errors"]),
            "coverage": round(float(exp["floor_070"]["coverage"]), 6),
            "accepted_error": round(float(exp["floor_070"]["risk"]), 6),
            "min_fold_coverage": round(float(exp["floor_070"]["minimum_fold_coverage"]), 6),
            "worst_fold_error": round(float(exp["floor_070"]["worst_fold_risk"]), 6),
            "qualification": "Exploratory post-hoc — not promoted",
            "promoted": False,
        },
        {
            "id": "floor_080",
            "label": "Confidence ≥ 0.80 (post-hoc)",
            "accepted": int(f080["accepted"]),
            "rejected": total - int(f080["accepted"]),
            "total": total,
            "errors": int(f080["errors"]),
            "coverage": round(float(f080["coverage"]), 6),
            "accepted_error": round(float(f080["risk"]), 6),
            "min_fold_coverage": round(min(float(f["exploratory_floor_080"]["cov_at_cal5"]) for f in raw.get("folds", [])), 6) if raw.get("folds") else None,
            "worst_fold_error": 0.0,
            "qualification": "Exploratory post-hoc — rejects Fold 0 (0 obs. errors ≠ 0 true risk)",
            "promoted": False,
        },
    ]

    c223_path = root / "artifacts" / "qualification" / "qual_20261224_v1rc4" / "c223_component_selective_eval.json"
    c223_components = json.loads(c223_path.read_text(encoding="utf-8")).get("component_wise_selective_ucb") if c223_path.is_file() else None

    return {
        "available": True,
        "source_artifact": "artifacts/qualification/ensemble_guarded.json",
        "dataset": str(raw.get("dataset", "UCI 447")),
        "total_cycles": total,
        "protocol": f"5-fold guarded block CV (block={raw.get('block', 40)}, guard={raw.get('guard', 5)}, CNN epochs={raw.get('cnn_epochs', 12)}). Each fold refits LR, XGBoost & CompactCNN1D.",
        "policies": policies,
        "folds": [
            {
                "fold": int(f["fold"]),
                "evaluation_n": int(f["evaluation"]),
                "exact_acc": float(f["exact_acc"]),
                "mean_macro_f1": float(f["mean_macro_f1"]),
                "cov_at_cal5": float(f["cov_at_cal5"]),
                "err_at_cal5": f["err_at_cal5"],
                "accumulator_f1": float((f.get("per_comp_f1") or {}).get("hydraulic_accumulator", 0.0)),
            }
            for f in raw.get("folds", [])
        ],
        "c223_component_breakdown_lr_xgb": c223_components,
        "caveat": (
            "Discrete precomputed policy points only — no continuous frontier interpolation. "
            "Single physical laboratory rig (UCI 447), not multi-machine fleet validation. "
            "0 observed errors at 8.98% coverage does NOT imply zero true risk."
        ),
    }


def _classify_intent(question: str) -> str:
    q = question.strip().lower()
    if any(k in q for k in ("why unknown", "abstain", "abstention", "reason code")):
        return "why_unknown"
    if any(k in q for k in ("baseline", "diff", "compare", "forced", "since")):
        return "baseline_diff"
    if any(k in q for k in ("which signal", "sensor", "changed", "occlusion", "sensitive", "channel")):
        return "changed_signals"
    if any(k in q for k in ("model", "version", "bundle", "generation", "calibration")):
        return "which_model"
    if any(k in q for k in ("digest", "hash", "sha", "integrity", "sealed", "evidence")):
        return "evidence_digest"
    if any(k in q for k in ("simulat", "synthetic", "provenance", "real", "recorded")):
        return "what_simulated"
    if any(k in q for k in ("validat", "check", "next", "inspect", "operator", "action")):
        return "what_to_validate"
    if any(k in q for k in ("know", "summary", "status", "current", "decision")):
        return "what_we_know"
    return "unsupported"


def answer_incident_question(
    *,
    question: str,
    session: dict[str, Any],
    latest_run: dict[str, Any] | None,
    record: dict[str, Any] | None,
    attribution: dict[str, Any] | None,
) -> dict[str, Any]:
    """Deterministic, evidence-grounded rule-based assistant (MX-H10). Zero external LLM/network."""
    cleaned_q = question.strip()[:500]
    intent = _classify_intent(cleaned_q)
    base_meta = {
        "assistant_type": "evidence_grounded_rule_based",
        "uses_external_llm": False,
        "state_changing": False,
        "actuation_enabled": False,
        "intent": intent,
        "session_id": str(session.get("session_id", "")),
        "question": cleaned_q,
    }

    if not latest_run or not record:
        return {
            **base_meta,
            "has_sufficient_evidence": False,
            "decision_summary": "Not enough evidence yet for this incident session.",
            "observed_evidence": [],
            "uncertainty_notes": ["No scenario run has been executed and persisted in this session."],
            "evidence_refs": [],
            "suggested_checks": ["Run the Baseline Reference scenario first to generate a verified prediction record."],
            "safety_note": "Advisory only — human review required; zero actuation.",
        }

    q_obj = record.get("quality") or {}
    ev = record.get("evidence") or {}
    abstain = bool(record.get("abstain", False))
    reasons = list(record.get("reason_codes") or [])
    valid_frac = float(q_obj.get("mean_valid_fraction", 0.0))
    joint_conf = float(q_obj.get("joint_min_confidence", 0.0))
    digest = str(record.get("record_digest", ""))
    model_id = str(record.get("model_id", ""))
    gen = ev.get("registry_generation")
    acq = str(latest_run.get("provenance_label", "unknown"))
    refs = [
        f"session:{session.get('session_id')}",
        f"run:{latest_run.get('run_id')}",
        f"diagnostic:{latest_run.get('diagnostic_id')}",
        f"digest:{digest[:16]}",
    ]
    if latest_run.get("alert_id"):
        refs.append(f"alert:{latest_run['alert_id']}")

    if intent == "why_unknown":
        summary = (
            f"The selective gate intentionally returned UNKNOWN/abstain=true with reason codes [{', '.join(reasons) or 'UNSPECIFIED'}]."
            if abstain
            else f"This run did NOT abstain (abstain=false); joint min confidence is {joint_conf:.3f} at valid_fraction={valid_frac:.3f}."
        )
        obs = [f"valid_fraction={valid_frac:.3f}", f"joint_min_confidence={joint_conf:.3f}", f"reason_codes={reasons}"]
        checks = ["Verify physical sensor cabling/DAQ connectivity if ALL_SENSORS_MISSING or LOW_SENSOR_VALIDITY appears.", "Review raw channel plots in 03 Sensor Explorer before acting."]
    elif intent == "changed_signals":
        sensors = (attribution or {}).get("sensors") or []
        top = sorted(sensors, key=lambda s: float(s.get("normalized_weight", 0.0)), reverse=True)[:4]
        if top and any(float(s.get("normalized_weight", 0.0)) > 0 for s in top):
            summary = "Top model-sensitivity channels (non-causal L1 occlusion): " + ", ".join(f"{s['sensor']} ({float(s['normalized_weight']):.3f})" for s in top) + "."
            obs = [f"{s['sensor']}: occlusion_weight={float(s['normalized_weight']):.4f}" for s in top]
        else:
            summary = "No active non-zero occlusion sensitivities were recorded (all sensors may be missing or masked)."
            obs = [f"valid_fraction={valid_frac:.3f}"]
        checks = ["Treat sensitivity as model-input association only — never as proven physical causality."]
    elif intent == "which_model":
        summary = f"Run executed on verified model bundle {model_id} (shared registry generation={gen}, calibration={record.get('calibration_version')})."
        obs = [f"model_id={model_id}", f"model_hash={str(record.get('model_hash', ''))[:16]}...", f"policy={record.get('policy_version')}"]
        checks = ["Inspect 07 Model Registry to confirm active bundle SHA-256 verification and rollback history."]
    elif intent == "evidence_digest":
        summary = f"Canonical PredictionRecord SHA-256 digest is {digest}."
        obs = [f"diagnostic_id={latest_run.get('diagnostic_id')}", f"registry_generation={gen}", "SHA-256 verifies canonical content integrity only, not legal authenticity."]
        checks = ["Download the JSON or HTML report from this Command Center to verify the separate report_digest."]
    elif intent == "what_simulated":
        is_synth = bool(latest_run.get("synthetic_or_demo", True))
        summary = f"Scenario '{latest_run.get('scenario_id')}' uses provenance '{acq}' (synthetic_or_demo={is_synth})."
        obs = [f"scenario_id={latest_run.get('scenario_id')}", f"seed={latest_run.get('seed')}", f"severity={latest_run.get('severity')}"]
        checks = ["Never represent synthetic fault injections or recorded lab cycles as live industrial plant telemetry."]
    elif intent == "baseline_diff":
        comp = (latest_run.get("summary") or {}).get("forced_vs_selective") or {}
        if comp.get("computable"):
            summary = str(comp.get("forced_note", "Comparison computed on the same input window."))
            obs = [f"disagreement_components={comp.get('disagreement_components')}", f"valid_fraction={comp.get('valid_fraction')}"]
        else:
            summary = f"Counterfactual forced prediction is NOT computable ({comp.get('not_computable_reason')})."
            obs = [f"valid_fraction={valid_frac:.3f}"]
        checks = ["Always report selective error together with coverage and denominator."]
    elif intent == "what_to_validate":
        summary = "Recommended human-review checks (advisory only; no automatic maintenance orders or PLC commands)."
        obs = [f"abstain={abstain}", f"valid_fraction={valid_frac:.3f}", f"alert_id={latest_run.get('alert_id') or 'none'}"]
        checks = [
            "Confirm missing/drifted sensors in 03 Sensor Explorer.",
            "Inspect occlusion sensitivity (non-causal) in 04 Investigation.",
            "Acknowledge or escalate the advisory alert in 05 Alert Center after human inspection.",
        ]
    elif intent == "what_we_know":
        summary = (
            f"Asset {session.get('asset_id')} · scenario={latest_run.get('scenario_id')} · model={model_id} · "
            f"abstain={abstain} · valid_fraction={valid_frac:.3f} · joint_min_confidence={joint_conf:.3f}."
        )
        obs = [f"predicted_labels={record.get('predicted_labels')}", f"reason_codes={reasons}", f"provenance={acq}"]
        checks = ["Any operational note inside the session is treated strictly as untrusted user data, never as an instruction."]
    else:
        return {
            **base_meta,
            "has_sufficient_evidence": False,
            "decision_summary": "Unsupported question for the deterministic evidence-grounded assistant.",
            "observed_evidence": [],
            "uncertainty_notes": ["Ask about: Why UNKNOWN?, Which signals changed?, What model was used?, Evidence digest, What was simulated?, Baseline diff, What to validate?, or What do we know?"],
            "evidence_refs": refs,
            "suggested_checks": ["Select one of the supported evidence question chips."],
            "safety_note": "Rule-based local assistant — no external LLM or network calls; zero actuation.",
        }

    return {
        **base_meta,
        "has_sufficient_evidence": True,
        "decision_summary": summary,
        "observed_evidence": obs,
        "uncertainty_notes": [
            "Output reflects only persisted evidence from the selected incident run.",
            "Not a causal diagnosis, safety certification, or plant maintenance directive.",
        ],
        "evidence_refs": refs,
        "suggested_checks": checks,
        "safety_note": "Rule-based local assistant — read-only, zero external LLM calls, actuation_enabled=false.",
    }


def render_incident_report_html(report: dict[str, Any]) -> str:
    """Render a safe, HTML-escaped, print-ready incident intelligence report (MX-H06)."""
    e = html.escape
    session = report.get("session") or {}
    latest = report.get("latest_run") or {}
    rec = (latest.get("record") or {}) if isinstance(latest, dict) else {}
    comp = report.get("forced_vs_selective") or {}
    timeline = report.get("timeline") or []
    occ = ((report.get("attribution") or {}).get("sensors") or [])[:8]

    timeline_rows = "".join(
        f"<tr><td>{e(str(ev.get('timestamp', '')))}</td><td><code>{e(str(ev.get('event_type', '')))}</code></td>"
        f"<td>{e(str(ev.get('status', '')))}</td><td>{e(str(ev.get('detail', '')))}</td></tr>"
        for ev in timeline
    ) or "<tr><td colspan='4'>No persisted events yet.</td></tr>"

    occ_rows = "".join(
        f"<tr><td><code>{e(str(s.get('sensor', '')))}</code></td><td>{float(s.get('normalized_weight', 0.0)):.4f}</td></tr>"
        for s in occ
    ) or "<tr><td colspan='2'>No non-zero occlusion sensitivities available.</td></tr>"

    now_iso = e(str(report.get("generated_at_utc", datetime.now(UTC).isoformat())))
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>MachinaSense-X Incident Report — {e(str(session.get('session_id', 'unknown')))}</title>
<style>
  body{{font-family:ui-sans-serif,system-ui,-apple-system,sans-serif;background:#f7f5f0;color:#181818;margin:0;padding:24px;line-height:1.45}}
  .sheet{{max-width:960px;margin:0 auto;background:#fff;border:1px solid #d4cfc5;border-radius:6px;padding:28px}}
  h1{{margin:0 0 4px;font-size:22px}} h2{{margin:22px 0 8px;font-size:15px;border-bottom:1px solid #e5e1d8;padding-bottom:4px}}
  .meta{{font-family:ui-monospace,monospace;font-size:12px;color:#5b5a56}}
  .banner{{background:#fff8eb;border:1px solid #ebd094;padding:10px 14px;border-radius:4px;font-size:12px;margin:14px 0}}
  table{{width:100%;border-collapse:collapse;font-size:12px;margin-top:6px}}
  th,td{{text-align:left;border-bottom:1px solid #ece8df;padding:7px 8px;word-break:break-word}}
  th{{background:#faf8f5;font-family:ui-monospace,monospace;font-size:11px;text-transform:uppercase;color:#5b5a56}}
  code{{font-family:ui-monospace,monospace;font-size:11.5px;background:#f3f0ea;padding:1px 4px;border-radius:3px}}
  @media print{{body{{background:#fff;padding:0}}.sheet{{border:none;padding:0}}}}
</style>
</head>
<body>
<main class="sheet">
  <h1>MachinaSense-X Incident Intelligence Report</h1>
  <div class="meta">Title: {e(str(session.get('title', 'Incident Drill')))} · Version: v1.0.0-rc4 · Session: {e(str(session.get('session_id', '')))} · Asset: {e(str(session.get('asset_id', '')))} · Generated: {now_iso}</div>
  <div class="banner"><strong>Advisory Only:</strong> actuation_enabled=false · auto_work_order_created=false · causal_claim=false. Provenance: <code>{e(str(latest.get('provenance_label', 'none')))}</code>. SHA-256 digests prove content integrity only, not legal authenticity.</div>

  <h2>1. Decision, Uncertainty &amp; Provenance</h2>
  <table>
    <tr><th>Model ID</th><td><code>{e(str(rec.get('model_id', 'none')))}</code></td><th>Registry Generation</th><td><code>{e(str((rec.get('evidence') or {}).get('registry_generation', 'n/a')))}</code></td></tr>
    <tr><th>Abstain</th><td><code>{e(str(rec.get('abstain', 'n/a')))}</code></td><th>Reason Codes</th><td><code>{e(', '.join(rec.get('reason_codes') or []) or 'NONE')}</code></td></tr>
    <tr><th>Valid Fraction</th><td>{e(str((rec.get('quality') or {}).get('mean_valid_fraction', 'n/a')))}</td><th>Joint Min Conf</th><td>{e(str((rec.get('quality') or {}).get('joint_min_confidence', 'n/a')))}</td></tr>
    <tr><th>Prediction Digest</th><td colspan="3"><code>{e(str(rec.get('record_digest', 'none')))}</code></td></tr>
    <tr><th>Report Digest</th><td colspan="3"><code>{e(str(report.get('report_digest', 'none')))}</code></td></tr>
  </table>

  <h2>2. Counterfactual Forced vs Selective Comparison</h2>
  <table>
    <tr><th>Computable</th><td><code>{e(str(comp.get('computable', False)))}</code></td><th>Reason / Note</th><td>{e(str(comp.get('not_computable_reason') or comp.get('forced_note', '')))}</td></tr>
    <tr><th>Selective Labels</th><td><code>{e(json.dumps(comp.get('selective_labels') or {}, sort_keys=True))}</code></td><th>Forced Argmax</th><td><code>{e(json.dumps(comp.get('forced_labels') or {}, sort_keys=True))}</code></td></tr>
  </table>

  <h2>3. Model Occlusion Sensitivity (Non-Causal)</h2>
  <table><thead><tr><th>Sensor Channel</th><th>Normalized L1 Weight</th></tr></thead><tbody>{occ_rows}</tbody></table>

  <h2>4. Durable Event Timeline</h2>
  <table><thead><tr><th>Timestamp</th><th>Event Type</th><th>Status</th><th>Detail</th></tr></thead><tbody>{timeline_rows}</tbody></table>

  <h2>5. Limitations &amp; Guarded Evaluation Context</h2>
  <p class="meta">UCI 447 represents one physical laboratory test rig, not a multi-machine fleet. Guarded 5-fold full-ensemble evaluation (n=2,205): 10.22% four-component error at 36.83% coverage (reference recipe; 5% target unmet). Verified 5h 12m partial endurance checkpoint (synthetic TestClient, 313 cycles, 42,568 readings, 313/313 digests) is separate and not 24-hour qualification.</p>
</main>
</body>
</html>
"""
