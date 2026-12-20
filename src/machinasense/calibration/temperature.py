"""Independent temperature scaling calibration, reliability diagrams, ECE, NLL, Brier (C21)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from scipy.optimize import minimize_scalar


def softmax_np(logits: np.ndarray) -> np.ndarray:
    z = logits.astype(np.float64)
    z = z - np.max(z, axis=1, keepdims=True)
    e = np.exp(z)
    return e / np.clip(np.sum(e, axis=1, keepdims=True), 1e-12, None)


def multiclass_nll(probs: np.ndarray, y_true_idx: np.ndarray) -> float:
    p = np.clip(probs[np.arange(len(y_true_idx)), y_true_idx], 1e-12, 1.0)
    return float(-np.mean(np.log(p)))


def multiclass_brier(probs: np.ndarray, y_true_idx: np.ndarray, n_classes: int) -> float:
    one_hot = np.zeros((len(y_true_idx), n_classes), dtype=np.float64)
    one_hot[np.arange(len(y_true_idx)), y_true_idx] = 1.0
    return float(np.mean(np.sum((probs - one_hot) ** 2, axis=1)))


def reliability_and_ece(
    probs: np.ndarray,
    y_true_idx: np.ndarray,
    n_bins: int = 10,
) -> dict[str, Any]:
    """Compute equal-width reliability bins, ECE, and MCE."""
    conf = np.max(probs, axis=1)
    pred = np.argmax(probs, axis=1)
    corr = (pred == y_true_idx).astype(np.float64)
    n = len(y_true_idx)
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    bins: list[dict[str, Any]] = []
    ece = 0.0
    mce = 0.0
    for b in range(n_bins):
        lo, hi = float(edges[b]), float(edges[b + 1])
        sel = (conf >= lo) & (conf <= hi) if b == 0 else (conf > lo) & (conf <= hi)
        count = int(sel.sum())
        if count == 0:
            bins.append({"lo": lo, "hi": hi, "count": 0, "mean_conf": None, "accuracy": None, "gap": None})
            continue
        m_conf = float(np.mean(conf[sel]))
        acc = float(np.mean(corr[sel]))
        gap = abs(acc - m_conf)
        ece += (count / n) * gap
        mce = max(mce, gap)
        bins.append(
            {
                "lo": lo,
                "hi": hi,
                "count": count,
                "mean_conf": m_conf,
                "accuracy": acc,
                "gap": gap,
            }
        )
    return {"n_samples": n, "n_bins": n_bins, "ece": float(ece), "mce": float(mce), "bins": bins}


@dataclass
class TemperatureCalibrator:
    """Per-component temperature scaling fitted STRICTLY on the disjoint calibration split."""

    temperatures: dict[str, float]
    version: str = "temp_scale_v1"

    @classmethod
    def fit(
        cls,
        cal_logits_by_comp: dict[str, np.ndarray],
        cal_y_idx_by_comp: dict[str, np.ndarray],
        *,
        t_min: float = 0.35,
        t_max: float = 10.0,
        reg_lambda: float = 0.01,
    ) -> TemperatureCalibrator:
        """Fit per-head temperature strictly on calibration split.

        Uses mild log-temperature regularization toward T=1.0 and safe lower bound ``t_min``
        to prevent extreme over-sharpening when a component is nearly separable on calibration.
        """
        temps: dict[str, float] = {}
        for comp, logits in cal_logits_by_comp.items():
            y = cal_y_idx_by_comp[comp]
            valid = y >= 0
            lg = logits[valid].astype(np.float64)
            yv = y[valid].astype(np.int64)
            if yv.size < 3:
                temps[comp] = 1.0
                continue

            def nll_obj(
                temp: float,
                _lg: np.ndarray = lg,
                _yv: np.ndarray = yv,
                _reg: float = reg_lambda,
            ) -> float:
                nll = multiclass_nll(softmax_np(_lg / temp), _yv)
                return nll + _reg * float(np.log(temp) ** 2)

            res = minimize_scalar(nll_obj, bounds=(t_min, t_max), method="bounded")
            temps[comp] = float(res.x) if res.success and np.isfinite(res.x) else 1.0
        return cls(temperatures=temps)

    def transform_logits(self, logits_by_comp: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
        return {
            comp: softmax_np(logits / self.temperatures.get(comp, 1.0))
            for comp, logits in logits_by_comp.items()
        }

    def transform_probs_via_log(self, probs_by_comp: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
        """For classical models without raw logits, apply log-probability temperature scaling."""
        out: dict[str, np.ndarray] = {}
        for comp, probs in probs_by_comp.items():
            log_p = np.log(np.clip(probs.astype(np.float64), 1e-12, 1.0))
            out[comp] = softmax_np(log_p / self.temperatures.get(comp, 1.0))
        return out

    def evaluate(
        self,
        raw_logits_by_comp: dict[str, np.ndarray],
        y_idx_by_comp: dict[str, np.ndarray],
        class_map: dict[str, list[str]],
        n_bins: int = 10,
    ) -> dict[str, Any]:
        raw_probs = {c: softmax_np(raw_logits_by_comp[c]) for c in class_map}
        cal_probs = self.transform_logits(raw_logits_by_comp)
        report: dict[str, Any] = {"version": self.version, "components": {}}
        for comp, classes in class_map.items():
            y = y_idx_by_comp[comp]
            valid = y >= 0
            yv = y[valid]
            rp = raw_probs[comp][valid]
            cp = cal_probs[comp][valid]
            r_rel = reliability_and_ece(rp, yv, n_bins=n_bins)
            c_rel = reliability_and_ece(cp, yv, n_bins=n_bins)
            report["components"][comp] = {
                "temperature": self.temperatures.get(comp, 1.0),
                "uncalibrated": {
                    "nll": multiclass_nll(rp, yv),
                    "brier": multiclass_brier(rp, yv, len(classes)),
                    "ece": r_rel["ece"],
                    "mce": r_rel["mce"],
                    "reliability": r_rel,
                },
                "calibrated": {
                    "nll": multiclass_nll(cp, yv),
                    "brier": multiclass_brier(cp, yv, len(classes)),
                    "ece": c_rel["ece"],
                    "mce": c_rel["mce"],
                    "reliability": c_rel,
                },
            }
        return report
