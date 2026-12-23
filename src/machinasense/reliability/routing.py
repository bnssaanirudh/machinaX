"""Validated champion-challenger routing & distinct-model shadow comparison (C172).

Labels identical model_id + model_hash explicitly as 'determinism_parity_check_only' so
self-comparison can NEVER masquerade as champion-challenger evaluation.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from sklearn.metrics import f1_score

from machinasense.data.hydraulic_spec import HYDRAULIC_CLASS_MAP


def compare_distinct_models(
    primary_records: list[dict[str, Any]],
    challenger_records: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compare two model prediction lists, explicitly flagging self-comparison vs true distinct pair."""
    n = min(len(primary_records), len(challenger_records))
    if n == 0:
        return {"n_compared": 0, "comparison_kind": "empty", "status": "NO_RECORDS"}

    p_id = str(primary_records[0].get("model_id", ""))
    p_hash = str(primary_records[0].get("model_hash", ""))
    c_id = str(challenger_records[0].get("model_id", ""))
    c_hash = str(challenger_records[0].get("model_hash", ""))
    is_self = (p_id == c_id) and (p_hash == c_hash)
    comp_kind = "determinism_parity_check_only" if is_self else "champion_challenger"

    label_matches = 0
    label_total = 0
    abstain_matches = 0
    max_prob_delta = 0.0
    prim_lats: list[float] = []
    chal_lats: list[float] = []

    for pr, cr in zip(primary_records[:n], challenger_records[:n], strict=True):
        if bool(pr.get("abstain")) == bool(cr.get("abstain")):
            abstain_matches += 1
        prim_lats.append(float(pr.get("latency_ms", 0.0)))
        chal_lats.append(float(cr.get("latency_ms", 0.0)))
        for comp, classes in HYDRAULIC_CLASS_MAP.items():
            if pr.get("predicted_labels", {}).get(comp) == cr.get("predicted_labels", {}).get(comp):
                label_matches += 1
            label_total += 1
            pm = pr.get("component_probabilities", {}).get(comp, {})
            cm = cr.get("component_probabilities", {}).get(comp, {})
            for cls_n in classes:
                delta = abs(float(pm.get(cls_n, 0.0)) - float(cm.get(cls_n, 0.0)))
                if delta > max_prob_delta:
                    max_prob_delta = delta

    if is_self:
        status = "PARITY_OK" if (abstain_matches == n and max_prob_delta < 1e-4) else "NONDETERMINISM_DETECTED"
    else:
        status = "DISTINCT_MODELS_COMPARED"

    return {
        "n_compared": n,
        "comparison_kind": comp_kind,
        "is_self_comparison": is_self,
        "primary_model_id": p_id,
        "challenger_model_id": c_id,
        "primary_model_hash": p_hash[:16],
        "challenger_model_hash": c_hash[:16],
        "component_label_agreement": round(label_matches / max(1, label_total), 5),
        "abstention_agreement": round(abstain_matches / n, 5),
        "max_abs_prob_delta": round(max_prob_delta, 6),
        "primary_latency_p50_ms": round(float(np.percentile(prim_lats, 50)), 3),
        "challenger_latency_p50_ms": round(float(np.percentile(chal_lats, 50)), 3),
        "primary_only_advisory_mutated": False,
        "status": status,
    }


def evaluate_routing_strategy(
    *,
    name: str,
    classical_probs: dict[str, np.ndarray],
    neural_probs: dict[str, np.ndarray],
    y_true: dict[str, np.ndarray],
    valid_fracs: np.ndarray,
    route_to_neural_mask: np.ndarray,
    abstain_mask: np.ndarray | None = None,
    classical_lat_ms: float = 0.0,
    neural_lat_ms: float = 0.0,
) -> dict[str, Any]:
    """Evaluate a routing decision across all 4 hydraulic components without hiding abstentions."""
    n = len(valid_fracs)
    ab_m = np.zeros(n, dtype=bool) if abstain_mask is None else np.asarray(abstain_mask, dtype=bool)
    acc_m = ~ab_m
    cov = float(acc_m.mean()) if n else 0.0

    f1s_all: list[float] = []
    f1s_acc: list[float] = []
    ece_vals: list[float] = []
    for comp, classes in HYDRAULIC_CLASS_MAP.items():
        p_c = classical_probs[comp]
        p_n = neural_probs[comp]
        p_mix = np.where(route_to_neural_mask[:, None], p_n, p_c)
        pred_idx = np.argmax(p_mix, axis=1)
        conf = np.max(p_mix, axis=1)
        yt = y_true[comp]
        f1s_all.append(float(f1_score(yt, pred_idx, labels=list(range(len(classes))), average="macro", zero_division=0)))
        if acc_m.any():
            f1s_acc.append(float(f1_score(yt[acc_m], pred_idx[acc_m], labels=list(range(len(classes))), average="macro", zero_division=0)))
        else:
            f1s_acc.append(0.0)
        # 10-bin ECE on non-abstained predictions
        if acc_m.any():
            ca = conf[acc_m]
            ok = (pred_idx[acc_m] == yt[acc_m]).astype(np.float64)
            edges = np.linspace(0.0, 1.0, 11)
            ece = 0.0
            for bi in range(10):
                bm = (ca >= edges[bi]) & (ca <= edges[bi + 1] if bi == 9 else ca < edges[bi + 1])
                if bm.any():
                    ece += float(bm.mean()) * abs(float(ok[bm].mean()) - float(ca[bm].mean()))
            ece_vals.append(ece)

    exact_ok = np.ones(n, dtype=bool)
    for comp in HYDRAULIC_CLASS_MAP:
        p_mix = np.where(route_to_neural_mask[:, None], neural_probs[comp], classical_probs[comp])
        exact_ok &= np.argmax(p_mix, axis=1) == y_true[comp]

    accepted_risk = float(1.0 - exact_ok[acc_m].mean()) if acc_m.any() else 0.0
    mean_lat = float(route_to_neural_mask.mean() * neural_lat_ms + (1.0 - route_to_neural_mask.mean()) * classical_lat_ms)
    return {
        "strategy": name,
        "n_samples": n,
        "coverage": round(cov, 4),
        "abstention_rate": round(1.0 - cov, 4),
        "routed_neural_fraction": round(float(route_to_neural_mask.mean()), 4),
        "mean_macro_f1_all": round(float(np.mean(f1s_all)), 4),
        "mean_macro_f1_accepted": round(float(np.mean(f1s_acc)), 4),
        "accepted_exact_error_risk": round(accepted_risk, 4),
        "mean_ece_accepted": round(float(np.mean(ece_vals)), 4) if ece_vals else None,
        "mean_est_latency_ms": round(mean_lat, 3),
    }
