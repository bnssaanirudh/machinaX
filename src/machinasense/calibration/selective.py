"""Selective diagnostic gate, reason codes, risk-coverage curve, and AURC (C25, C71)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass
class SelectivePolicy:
    """Confidence + sensor quality abstention gate tuned STRICTLY on calibration split."""

    min_confidence: float = 0.5
    min_mean_valid_fraction: float = 0.35
    max_flagged_channels_ratio: float = 0.65
    version: str = "selective_v1"

    def decide(
        self,
        probs_by_comp: dict[str, dict[str, float]],
        quality_summary: dict[str, Any],
    ) -> tuple[bool, list[str], float]:
        """Return ``(abstain, reason_codes, joint_min_confidence)``."""
        reasons: list[str] = []
        if quality_summary.get("all_missing", False):
            reasons.append("ALL_SENSORS_MISSING")
        mean_valid = float(quality_summary.get("mean_valid_fraction", 1.0))
        if mean_valid < self.min_mean_valid_fraction:
            reasons.append("LOW_SENSOR_VALIDITY")
        n_tot = max(1, int(quality_summary.get("n_channels_total", 1)))
        n_flag = int(quality_summary.get("n_channels_flagged", 0))
        if (n_flag / n_tot) > self.max_flagged_channels_ratio:
            reasons.append("EXCESSIVE_SENSOR_QUALITY_FLAGS")

        head_confs = [max(p.values()) for p in probs_by_comp.values()]
        joint_conf = float(min(head_confs)) if head_confs else 0.0
        if joint_conf < self.min_confidence:
            reasons.append("LOW_PREDICTION_CONFIDENCE")

        return bool(reasons), reasons, joint_conf

    @classmethod
    def tune_on_calibration(
        cls,
        cal_probs_by_comp: dict[str, np.ndarray],
        cal_y_idx_by_comp: dict[str, np.ndarray],
        cal_quality_summaries: list[dict[str, Any]],
        *,
        target_risk: float = 0.05,
        min_coverage: float = 0.5,
        min_mean_valid_fraction: float = 0.35,
        max_flagged_channels_ratio: float = 0.65,
    ) -> tuple[SelectivePolicy, dict[str, Any]]:
        """Tune confidence threshold on calibration split to minimize risk under coverage floor."""
        comps = list(cal_probs_by_comp.keys())
        n = len(cal_quality_summaries)
        if n == 0:
            return cls(version="selective_v1"), {"note": "Empty calibration split; default policy kept."}

        head_max_p = np.column_stack([np.max(cal_probs_by_comp[c], axis=1) for c in comps])
        joint_conf = np.min(head_max_p, axis=1)
        exact_correct = np.ones(n, dtype=bool)
        for c in comps:
            pred = np.argmax(cal_probs_by_comp[c], axis=1)
            exact_correct &= pred == cal_y_idx_by_comp[c]

        quality_ok = np.array(
            [
                (not q.get("all_missing", False))
                and float(q.get("mean_valid_fraction", 1.0)) >= min_mean_valid_fraction
                and (int(q.get("n_channels_flagged", 0)) / max(1, int(q.get("n_channels_total", 1))))
                <= max_flagged_channels_ratio
                for q in cal_quality_summaries
            ],
            dtype=bool,
        )

        # Candidate grid sorted descending over unique calibration confidences + standard grid
        grid = np.unique(np.concatenate([np.linspace(0.25, 0.99, 75), joint_conf]))
        best_tau = 0.5
        best_cov = 0.0
        best_risk = 1.0
        found_target = False

        for tau in grid:
            acc = quality_ok & (joint_conf >= tau)
            cov = float(acc.mean())
            if cov < min_coverage or acc.sum() == 0:
                continue
            risk = float(1.0 - exact_correct[acc].mean())
            if risk <= target_risk:
                if (not found_target) or (cov > best_cov):
                    found_target = True
                    best_tau = float(tau)
                    best_cov = cov
                    best_risk = risk
            elif not found_target and (
                (risk < best_risk) or (abs(risk - best_risk) < 1e-9 and cov > best_cov)
            ):
                best_tau = float(tau)
                best_cov = cov
                best_risk = risk

        pol = cls(
            min_confidence=best_tau,
            min_mean_valid_fraction=min_mean_valid_fraction,
            max_flagged_channels_ratio=max_flagged_channels_ratio,
        )
        return pol, {
            "target_risk": target_risk,
            "min_coverage_constraint": min_coverage,
            "achieved_target_risk_on_cal": found_target,
            "cal_threshold": best_tau,
            "cal_coverage": best_cov,
            "cal_accepted_risk": best_risk,
            "n_calibration": n,
        }


def risk_coverage_curve(
    confidence: np.ndarray,
    is_correct: np.ndarray,
    *,
    quality_ok: np.ndarray | None = None,
) -> dict[str, Any]:
    """Compute exact risk-coverage curve and AURC (Area Under Risk-Coverage curve).

    Abstentions are NEVER counted as correct: risk is errors / accepted_count.
    """
    n = len(confidence)
    if n == 0:
        return {"coverages": [], "risks": [], "aurc": None, "n_samples": 0}
    conf_eff = confidence.astype(np.float64).copy()
    if quality_ok is not None:
        # Rank quality-failed samples strictly last so they are rejected first
        conf_eff = np.where(quality_ok, conf_eff, -1.0)
    order = np.argsort(-conf_eff, kind="mergesort")
    correct_sorted = is_correct[order].astype(np.float64)
    cum_errors = np.cumsum(1.0 - correct_sorted)
    counts = np.arange(1, n + 1, dtype=np.float64)
    coverages = counts / float(n)
    risks = cum_errors / counts
    # AURC = mean risk across all coverage steps (equivalent to trapezoidal integral over (0,1])
    aurc = float(np.mean(risks))
    return {
        "n_samples": n,
        "aurc": aurc,
        "full_coverage_risk": float(risks[-1]),
        "coverages": [float(c) for c in coverages],
        "risks": [float(r) for r in risks],
    }
