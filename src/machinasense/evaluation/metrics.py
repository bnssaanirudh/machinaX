"""Comprehensive multi-component diagnostic evaluator (C16)."""

from __future__ import annotations

from typing import Any

import numpy as np
from sklearn.metrics import (
    average_precision_score,
    balanced_accuracy_score,
    confusion_matrix,
    f1_score,
    precision_recall_fscore_support,
)


def compute_component_metrics(
    y_true: list[str],
    y_pred: list[str],
    probs: np.ndarray,
    legal_classes: list[str],
    *,
    binary_event_positive: str | None = None,
) -> dict[str, Any]:
    """Compute macro-F1, balanced acc, per-class P/R/F1/support, confusion matrix, and optional PR-AUC."""
    n = len(y_true)
    if n == 0:
        raise ValueError("Cannot compute metrics on empty slice")
    if len(y_pred) != n or probs.shape != (n, len(legal_classes)):
        raise ValueError(
            f"Shape mismatch: y_true={n}, y_pred={len(y_pred)}, probs={probs.shape}, classes={len(legal_classes)}"
        )

    present_labels = sorted(set(y_true), key=lambda x: legal_classes.index(x) if x in legal_classes else 999)
    macro_f1_all = float(
        f1_score(y_true, y_pred, labels=legal_classes, average="macro", zero_division=0)
    )
    macro_f1_present = float(
        f1_score(y_true, y_pred, labels=present_labels, average="macro", zero_division=0)
    )
    bal_acc = float(balanced_accuracy_score(y_true, y_pred))
    acc = float(np.mean([a == b for a, b in zip(y_true, y_pred, strict=True)]))

    prec, rec, f1_arr, sup = precision_recall_fscore_support(
        y_true, y_pred, labels=legal_classes, average=None, zero_division=0
    )
    per_class = {
        cls_name: {
            "precision": float(prec[i]),
            "recall": float(rec[i]),
            "f1": float(f1_arr[i]),
            "support": int(sup[i]),
        }
        for i, cls_name in enumerate(legal_classes)
    }

    cm = confusion_matrix(y_true, y_pred, labels=legal_classes).tolist()

    out: dict[str, Any] = {
        "n_samples": n,
        "accuracy": acc,
        "balanced_accuracy": bal_acc,
        "macro_f1": macro_f1_present,
        "macro_f1_all_legal_classes": macro_f1_all,
        "present_classes": present_labels,
        "per_class": per_class,
        "confusion_matrix": {"labels": list(legal_classes), "matrix": cm},
    }

    if binary_event_positive is not None:
        if binary_event_positive not in legal_classes:
            raise ValueError(f"binary_event_positive '{binary_event_positive}' not in {legal_classes}")
        pos_idx = legal_classes.index(binary_event_positive)
        y_bin = np.array([1 if y == binary_event_positive else 0 for y in y_true], dtype=int)
        pos_support = int(y_bin.sum())
        neg_support = int(n - pos_support)
        if pos_support > 0 and neg_support > 0:
            pr_auc = float(average_precision_score(y_bin, probs[:, pos_idx]))
            out["pr_auc"] = {
                "event_definition": f"label != optimal (or == '{binary_event_positive}')",
                "positive_label": binary_event_positive,
                "positive_support": pos_support,
                "negative_support": neg_support,
                "value": pr_auc,
            }
        else:
            out["pr_auc"] = {
                "positive_label": binary_event_positive,
                "positive_support": pos_support,
                "negative_support": neg_support,
                "value": None,
                "note": "Undefined: requires both positive and negative support.",
            }
    return out


def evaluate_multicomponent(
    y_true_by_comp: dict[str, list[str]],
    probs_by_comp: dict[str, np.ndarray],
    class_map: dict[str, list[str]],
    *,
    y_pred_by_comp: dict[str, list[str]] | None = None,
    optimal_class_by_comp: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Evaluate all components independently plus exact multi-component match accuracy."""
    comps = list(class_map.keys())
    per_comp: dict[str, Any] = {}
    preds_resolved: dict[str, list[str]] = {}
    n_samples: int | None = None

    for comp in comps:
        classes = class_map[comp]
        yt = y_true_by_comp[comp]
        probs = probs_by_comp[comp]
        if n_samples is None:
            n_samples = len(yt)
        elif len(yt) != n_samples:
            raise ValueError(f"Sample count mismatch on component '{comp}'")
        if y_pred_by_comp is not None and comp in y_pred_by_comp:
            yp = y_pred_by_comp[comp]
        else:
            yp = [classes[int(i)] for i in np.argmax(probs, axis=1)]
        preds_resolved[comp] = yp

        metric = compute_component_metrics(yt, yp, probs, classes)
        # Optional binary fault-vs-optimal PR-AUC when optimal class is well-defined
        if optimal_class_by_comp and comp in optimal_class_by_comp:
            opt_cls = optimal_class_by_comp[comp]
            if opt_cls in classes:
                opt_idx = classes.index(opt_cls)
                p_fault = 1.0 - probs[:, opt_idx]
                y_fault = np.array([0 if y == opt_cls else 1 for y in yt], dtype=int)
                pos_sup = int(y_fault.sum())
                neg_sup = int(len(yt) - pos_sup)
                metric["fault_vs_optimal_pr_auc"] = {
                    "definition": f"label != '{opt_cls}'",
                    "positive_support": pos_sup,
                    "negative_support": neg_sup,
                    "value": float(average_precision_score(y_fault, p_fault))
                    if (pos_sup > 0 and neg_sup > 0)
                    else None,
                }
        per_comp[comp] = metric

    assert n_samples is not None
    exact_matches = sum(
        1
        for i in range(n_samples)
        if all(preds_resolved[c][i] == y_true_by_comp[c][i] for c in comps)
    )
    mean_macro_f1 = float(np.mean([per_comp[c]["macro_f1"] for c in comps]))
    mean_bal_acc = float(np.mean([per_comp[c]["balanced_accuracy"] for c in comps]))
    return {
        "n_samples": n_samples,
        "components": per_comp,
        "mean_macro_f1": mean_macro_f1,
        "mean_balanced_accuracy": mean_bal_acc,
        "exact_multicomponent_accuracy": float(exact_matches / n_samples),
        "exact_multicomponent_correct": int(exact_matches),
    }


def recompute_metrics_from_predictions(
    prediction_rows: list[dict[str, Any]],
    class_map: dict[str, list[str]],
    *,
    optimal_class_by_comp: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Recompute all diagnostic metrics purely from retained per-sample prediction records."""
    y_true: dict[str, list[str]] = {c: [] for c in class_map}
    y_pred: dict[str, list[str]] = {c: [] for c in class_map}
    probs_lists: dict[str, list[list[float]]] = {c: [] for c in class_map}

    for row in prediction_rows:
        for comp, classes in class_map.items():
            y_true[comp].append(str(row["y_true"][comp]))
            y_pred[comp].append(str(row["y_pred"][comp]))
            p_map = row["probabilities"][comp]
            probs_lists[comp].append([float(p_map[k]) for k in classes])

    probs = {c: np.asarray(probs_lists[c], dtype=np.float64) for c in class_map}
    return evaluate_multicomponent(
        y_true,
        probs,
        class_map,
        y_pred_by_comp=y_pred,
        optimal_class_by_comp=optimal_class_by_comp,
    )
