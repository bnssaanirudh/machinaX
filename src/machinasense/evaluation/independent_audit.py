"""Independent second-process evidence verifier and metric recomputer (C55, C94).

Deliberately avoids importing ``machinasense.evaluation.metrics`` so headline metrics
are independently recomputed from raw per-sample JSONL predictions.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path
from typing import Any

from machinasense.hashing import sha256_file


def _independent_f1_macro(y_true: list[str], y_pred: list[str]) -> float:
    classes = sorted(set(y_true))
    if not classes:
        return 0.0
    f1s: list[float] = []
    for c in classes:
        tp = sum(1 for yt, yp in zip(y_true, y_pred, strict=True) if yt == c and yp == c)
        fp = sum(1 for yt, yp in zip(y_true, y_pred, strict=True) if yt != c and yp == c)
        fn = sum(1 for yt, yp in zip(y_true, y_pred, strict=True) if yt == c and yp != c)
        denom = 2 * tp + fp + fn
        f1s.append((2.0 * tp / denom) if denom > 0 else 0.0)
    return sum(f1s) / len(f1s)


def _independent_balanced_acc(y_true: list[str], y_pred: list[str]) -> float:
    classes = sorted(set(y_true))
    if not classes:
        return 0.0
    recalls: list[float] = []
    for c in classes:
        tp = sum(1 for yt, yp in zip(y_true, y_pred, strict=True) if yt == c and yp == c)
        fn = sum(1 for yt, yp in zip(y_true, y_pred, strict=True) if yt == c and yp != c)
        denom = tp + fn
        recalls.append((tp / denom) if denom > 0 else 0.0)
    return sum(recalls) / len(recalls)


def recompute_from_jsonl(jsonl_path: Path, components: list[str]) -> dict[str, Any]:
    rows = [
        json.loads(line)
        for line in jsonl_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    n = len(rows)
    if n == 0:
        raise ValueError(f"Empty prediction file: {jsonl_path}")

    abstained = sum(1 for r in rows if bool(r.get("abstain", False)))
    accepted_rows = [r for r in rows if not bool(r.get("abstain", False))]

    comp_metrics: dict[str, Any] = {}
    for c in components:
        yt = [str(r["y_true"][c]) for r in rows]
        yp = [str(r["y_pred"][c]) for r in rows]
        acc = sum(1 for a, b in zip(yt, yp, strict=True) if a == b) / n
        f1m = _independent_f1_macro(yt, yp)
        bacc = _independent_balanced_acc(yt, yp)
        support = dict(sorted(Counter(yt).items()))

        # Probability normalization sanity check
        for r in rows:
            pm = r["probabilities"][c]
            s = sum(float(v) for v in pm.values())
            if not math.isfinite(s) or abs(s - 1.0) > 1e-3:
                raise ValueError(f"Invalid probability sum {s} in {jsonl_path} sample {r['sample_id']} comp {c}")

        # Accepted-only error rate when selective abstention is active
        acc_err = None
        if accepted_rows:
            ayt = [str(r["y_true"][c]) for r in accepted_rows]
            ayp = [str(r["y_pred"][c]) for r in accepted_rows]
            acc_err = sum(1 for a, b in zip(ayt, ayp, strict=True) if a != b) / len(accepted_rows)

        comp_metrics[c] = {
            "n": n,
            "accuracy": acc,
            "balanced_accuracy": bacc,
            "macro_f1": f1m,
            "accepted_error_rate": acc_err,
            "support": support,
        }

    exact = sum(
        1
        for r in rows
        if (not bool(r.get("abstain", False)))
        and all(str(r["y_pred"][c]) == str(r["y_true"][c]) for c in components)
    ) / n

    return {
        "file": str(jsonl_path),
        "n_samples": n,
        "abstained_count": abstained,
        "accepted_count": len(accepted_rows),
        "coverage": len(accepted_rows) / n,
        "exact_multicomponent_accuracy": exact,
        "mean_macro_f1": sum(comp_metrics[c]["macro_f1"] for c in components) / len(components),
        "components": comp_metrics,
    }


def verify_stage1_directory(run_dir: Path, *, tol: float = 1e-6) -> dict[str, Any]:
    summary_path = run_dir / "stage1_summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    components = list(
        next(iter(summary["baselines"].values()))["splits"]["test"]["components"].keys()
    )

    hash_mismatches: list[str] = []
    for rel_path, expected in summary["artifact_hashes"].items():
        fp = run_dir / rel_path
        if not fp.is_file():
            hash_mismatches.append(f"MISSING:{rel_path}")
            continue
        actual = sha256_file(fp)
        if actual != expected:
            hash_mismatches.append(f"MISMATCH:{rel_path}:{actual}!={expected}")

    metric_mismatches: list[str] = []
    verified_entries = 0
    seed = summary["seed"]
    for model_name, m_data in summary["baselines"].items():
        for split_name in ("validation", "calibration", "test"):
            jp = run_dir / "predictions" / f"{model_name}_{split_name}_seed{seed}.jsonl"
            recomp = recompute_from_jsonl(jp, components)
            reported = m_data["splits"][split_name]
            if recomp["n_samples"] != reported["n_samples"]:
                metric_mismatches.append(f"{model_name}/{split_name}: n_samples mismatch")
            if abs(recomp["mean_macro_f1"] - reported["mean_macro_f1"]) > tol:
                metric_mismatches.append(
                    f"{model_name}/{split_name}: mean_macro_f1 {recomp['mean_macro_f1']} vs {reported['mean_macro_f1']}"
                )
            if abs(recomp["exact_multicomponent_accuracy"] - reported["exact_multicomponent_accuracy"]) > tol:
                metric_mismatches.append(
                    f"{model_name}/{split_name}: exact_acc mismatch"
                )
            for c in components:
                if abs(recomp["components"][c]["macro_f1"] - reported["components"][c]["macro_f1"]) > tol:
                    metric_mismatches.append(f"{model_name}/{split_name}/{c}: macro_f1 mismatch")
                if abs(recomp["components"][c]["balanced_accuracy"] - reported["components"][c]["balanced_accuracy"]) > tol:
                    metric_mismatches.append(f"{model_name}/{split_name}/{c}: balanced_acc mismatch")
            verified_entries += 1

    ok = (not hash_mismatches) and (not metric_mismatches)
    return {
        "ok": ok,
        "run_dir": str(run_dir),
        "dataset_id": summary["dataset_id"],
        "acquisition_type": summary["acquisition_type"],
        "verified_prediction_files": verified_entries,
        "hash_mismatches": hash_mismatches,
        "metric_mismatches": metric_mismatches,
    }


def verify_hash_manifest(manifest_path: Path) -> dict[str, Any]:
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    base = manifest_path.parent
    hashes = data.get("files_sha256") or data.get("artifact_hashes") or {}
    bad: list[str] = []
    for rel, exp in hashes.items():
        fp = base / rel
        if not fp.is_file():
            bad.append(f"MISSING:{rel}")
        elif sha256_file(fp) != exp:
            bad.append(f"MISMATCH:{rel}")
    return {"ok": not bad, "checked": len(hashes), "mismatches": bad}


def verify_stage2_directory(run_dir: Path, *, tol: float = 1e-6) -> dict[str, Any]:
    """Independently verify Stage II artifact hashes and recompute neural test metrics."""
    summary = json.loads((run_dir / "stage2_summary.json").read_text(encoding="utf-8"))
    components = list(next(iter(summary["models"].values()))["test_metrics"]["components"].keys())
    seed = summary["seed"]

    hash_mismatches: list[str] = []
    for rel_path, expected in summary["artifact_hashes"].items():
        fp = run_dir / rel_path
        if not fp.is_file():
            hash_mismatches.append(f"MISSING:{rel_path}")
        elif sha256_file(fp) != expected:
            hash_mismatches.append(f"MISMATCH:{rel_path}")

    metric_mismatches: list[str] = []
    verified_files = 0
    for arch, m_data in summary["models"].items():
        for split_name in ("validation", "calibration", "test"):
            jp = run_dir / "predictions" / f"{arch}_{split_name}_seed{seed}.jsonl"
            recomp = recompute_from_jsonl(jp, components)
            reported = m_data["splits"][split_name]
            if recomp["n_samples"] != reported["n_samples"]:
                metric_mismatches.append(f"{arch}/{split_name}: n_samples mismatch")
            if abs(recomp["mean_macro_f1"] - reported["mean_macro_f1"]) > tol:
                metric_mismatches.append(
                    f"{arch}/{split_name}: mean_macro_f1 {recomp['mean_macro_f1']} vs {reported['mean_macro_f1']}"
                )
            if abs(recomp["exact_multicomponent_accuracy"] - reported["exact_multicomponent_accuracy"]) > tol:
                metric_mismatches.append(f"{arch}/{split_name}: exact_acc mismatch")
            verified_files += 1

    ok = (not hash_mismatches) and (not metric_mismatches)
    return {
        "ok": ok,
        "run_dir": str(run_dir),
        "dataset_id": summary["dataset_id"],
        "acquisition_type": summary["acquisition_type"],
        "verified_prediction_files": verified_files,
        "hash_mismatches": hash_mismatches,
        "metric_mismatches": metric_mismatches,
    }


def verify_matrix_directory(run_dir: Path, *, tol: float = 1e-6) -> dict[str, Any]:
    """Independently verify multi-seed benchmark matrix JSONLs and artifact hashes (C55, C94)."""
    summary = json.loads((run_dir / "matrix_summary.json").read_text(encoding="utf-8"))
    components = list(summary["components"])
    hash_mismatches: list[str] = []
    for rel_path, expected in summary["artifact_hashes"].items():
        fp = run_dir / rel_path
        if not fp.is_file():
            hash_mismatches.append(f"MISSING:{rel_path}")
        elif sha256_file(fp) != expected:
            hash_mismatches.append(f"MISMATCH:{rel_path}")

    metric_mismatches: list[str] = []
    verified_files = 0
    for entry in summary["seed_runs"]:
        jp = run_dir / entry["predictions_rel_path"]
        recomp = recompute_from_jsonl(jp, components)
        if recomp["n_samples"] != entry["n_test"]:
            metric_mismatches.append(f"{entry['model']}/s{entry['seed']}: n mismatch")
        if abs(recomp["mean_macro_f1"] - entry["mean_macro_f1"]) > tol:
            metric_mismatches.append(
                f"{entry['model']}/s{entry['seed']}: macro_f1 {recomp['mean_macro_f1']} vs {entry['mean_macro_f1']}"
            )
        if abs(recomp["exact_multicomponent_accuracy"] - entry["exact_acc"]) > tol:
            metric_mismatches.append(f"{entry['model']}/s{entry['seed']}: exact_acc mismatch")
        verified_files += 1

    ok = (not hash_mismatches) and (not metric_mismatches)
    return {
        "ok": ok,
        "run_dir": str(run_dir),
        "dataset_id": summary["dataset_id"],
        "acquisition_type": summary["acquisition_type"],
        "verified_prediction_files": verified_files,
        "hash_mismatches": hash_mismatches,
        "metric_mismatches": metric_mismatches,
    }
