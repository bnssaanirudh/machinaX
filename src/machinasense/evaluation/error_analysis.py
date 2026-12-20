"""Stratified error analysis by severity, group/block, and stability metadata (C17)."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

import numpy as np


def run_error_analysis(
    prediction_rows: list[dict[str, Any]],
    components: list[str],
    *,
    split_name: str = "test",
) -> dict[str, Any]:
    """Stratify errors cleanly with denominators and support visible.

    Uses ``stable_flag`` strictly for post-hoc diagnostic stratification (never as input).
    """
    n_total = len(prediction_rows)
    by_severity: dict[str, dict[str, dict[str, Any]]] = {}
    by_stability: dict[str, dict[str, dict[str, Any]]] = {}
    by_group: dict[str, dict[str, Any]] = {}
    error_taxonomy: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))

    for comp in components:
        sev_buckets: dict[str, list[int]] = defaultdict(list)
        stab_buckets: dict[str, list[int]] = defaultdict(list)
        for row in prediction_rows:
            yt = str(row["y_true"][comp])
            yp = str(row["y_pred"][comp])
            abstained = bool(row.get("abstain", False)) or yp == "UNKNOWN"
            correct = int((not abstained) and (yt == yp))
            sev_buckets[yt].append(correct)
            if not abstained and yt != yp:
                error_taxonomy[comp][f"{yt}->{yp}"] += 1
            elif abstained:
                error_taxonomy[comp][f"{yt}->UNKNOWN"] += 1

            stab_val = row.get("metadata", {}).get("stable_flag")
            if stab_val is not None:
                stab_buckets[str(int(stab_val))].append(correct)

        by_severity[comp] = {
            k: {
                "support": len(v),
                "correct": int(sum(v)),
                "error_count": int(len(v) - sum(v)),
                "accuracy": float(np.mean(v)),
            }
            for k, v in sorted(sev_buckets.items())
        }
        by_stability[comp] = {
            k: {
                "support": len(v),
                "correct": int(sum(v)),
                "error_count": int(len(v) - sum(v)),
                "accuracy": float(np.mean(v)),
            }
            for k, v in sorted(stab_buckets.items())
        }

    # Group/block stratification (exact multi-component match + per-component errors)
    grp_rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in prediction_rows:
        grp_rows[str(row.get("group_id", "unknown"))].append(row)

    for gid, rows in sorted(grp_rows.items()):
        exact = sum(
            1
            for r in rows
            if (not bool(r.get("abstain", False)))
            and all(str(r["y_pred"][c]) == str(r["y_true"][c]) for c in components)
        )
        by_group[gid] = {
            "support": len(rows),
            "exact_correct": exact,
            "exact_accuracy": float(exact / len(rows)),
            "abstained_count": sum(1 for r in rows if bool(r.get("abstain", False))),
        }

    return {
        "split": split_name,
        "n_samples": n_total,
        "n_groups": len(by_group),
        "by_severity": by_severity,
        "by_stability_metadata": by_stability,
        "by_group": by_group,
        "error_taxonomy": {c: dict(sorted(m.items(), key=lambda kv: -kv[1])) for c, m in error_taxonomy.items()},
    }
