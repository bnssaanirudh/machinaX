"""Shadow-mode model comparison & parity checker (C165).

Compares primary active PredictionRecord outputs against a shadow model (e.g., alternate
checkpoint or ONNX Runtime export) without altering primary advisory decisions.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from machinasense.data.hydraulic_spec import HYDRAULIC_CLASS_MAP


def compare_shadow_predictions(
    primary_records: list[dict[str, Any]],
    shadow_records: list[dict[str, Any]],
) -> dict[str, Any]:
    """Measure label agreement, abstention agreement, max probability delta, and latency delta."""
    n = min(len(primary_records), len(shadow_records))
    if n == 0:
        return {"n_compared": 0, "status": "NO_RECORDS"}

    label_matches = 0
    label_total = 0
    abstain_matches = 0
    max_prob_delta = 0.0
    prim_lats: list[float] = []
    shad_lats: list[float] = []

    for pr, sr in zip(primary_records[:n], shadow_records[:n], strict=True):
        if bool(pr.get("abstain")) == bool(sr.get("abstain")):
            abstain_matches += 1
        prim_lats.append(float(pr.get("latency_ms", 0.0)))
        shad_lats.append(float(sr.get("latency_ms", 0.0)))
        for comp, classes in HYDRAULIC_CLASS_MAP.items():
            if pr.get("predicted_labels", {}).get(comp) == sr.get("predicted_labels", {}).get(comp):
                label_matches += 1
            label_total += 1
            p_map = pr.get("component_probabilities", {}).get(comp, {})
            s_map = sr.get("component_probabilities", {}).get(comp, {})
            for cls_name in classes:
                delta = abs(float(p_map.get(cls_name, 0.0)) - float(s_map.get(cls_name, 0.0)))
                if delta > max_prob_delta:
                    max_prob_delta = delta

    return {
        "n_compared": n,
        "primary_model_id": str(primary_records[0].get("model_id", "")),
        "shadow_model_id": str(shadow_records[0].get("model_id", "")),
        "component_label_agreement": round(label_matches / max(1, label_total), 5),
        "abstention_agreement": round(abstain_matches / n, 5),
        "max_abs_prob_delta": round(max_prob_delta, 6),
        "primary_latency_p50_ms": round(float(np.percentile(prim_lats, 50)), 3),
        "shadow_latency_p50_ms": round(float(np.percentile(shad_lats, 50)), 3),
        "primary_only_advisory_mutated": False,
        "status": "PARITY_OK" if (abstain_matches == n and max_prob_delta < 1e-3) else "DIVERGENCE_DETECTED",
    }
