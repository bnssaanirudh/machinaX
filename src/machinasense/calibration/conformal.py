"""Component-wise split conformal prediction sets using disjoint calibration split (C26)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass
class SplitConformalCalibrator:
    """APS/LAC-style nonconformity quantile predictor (1 - p_true_class).

    Valid for marginal coverage ONLY under exchangeability between calibration and test.
    Never claim shifted-data coverage guarantees without additional assumptions.
    """

    alpha: float
    quantiles: dict[str, float]
    cal_sizes: dict[str, int]
    class_map: dict[str, list[str]]

    @classmethod
    def fit(
        cls,
        cal_probs_by_comp: dict[str, np.ndarray],
        cal_y_idx_by_comp: dict[str, np.ndarray],
        class_map: dict[str, list[str]],
        alpha: float = 0.1,
    ) -> SplitConformalCalibrator:
        if not (0.0 < alpha < 1.0):
            raise ValueError(f"alpha must be in (0, 1), got {alpha}")
        quantiles: dict[str, float] = {}
        cal_sizes: dict[str, int] = {}
        for comp in class_map:
            probs = cal_probs_by_comp[comp]
            y = cal_y_idx_by_comp[comp]
            valid = y >= 0
            pv = probs[valid]
            yv = y[valid]
            n = len(yv)
            cal_sizes[comp] = n
            if n == 0:
                quantiles[comp] = 1.0
                continue
            scores = 1.0 - np.clip(pv[np.arange(n), yv], 0.0, 1.0)
            # Finite-sample conformal quantile level: ceil((n + 1)(1 - alpha)) / n
            k = min(n, max(1, math.ceil((n + 1) * (1.0 - alpha))))
            quantiles[comp] = float(np.sort(scores)[k - 1])
        return cls(
            alpha=alpha,
            quantiles=quantiles,
            cal_sizes=cal_sizes,
            class_map={k: list(v) for k, v in class_map.items()},
        )

    def predict_sets(self, probs_by_comp: dict[str, np.ndarray]) -> dict[str, list[list[str]]]:
        out: dict[str, list[list[str]]] = {}
        for comp, classes in self.class_map.items():
            q = self.quantiles[comp]
            probs = probs_by_comp[comp]
            sets_c: list[list[str]] = []
            for row in probs:
                included = [classes[j] for j in range(len(classes)) if (1.0 - float(row[j])) <= q]
                if not included:
                    # Guarantee non-empty only if requested; wait: empty set is actually informative under shift,
                    # so record exact thresholded set and expose empty_rate in evaluation.
                    sets_c.append([])
                else:
                    sets_c.append(included)
            out[comp] = sets_c
        return out

    def evaluate(
        self,
        probs_by_comp: dict[str, np.ndarray],
        y_idx_by_comp: dict[str, np.ndarray],
    ) -> dict[str, Any]:
        sets = self.predict_sets(probs_by_comp)
        out: dict[str, Any] = {
            "alpha": self.alpha,
            "nominal_target_coverage": 1.0 - self.alpha,
            "assumption_note": "Marginal coverage requires exchangeability between calibration and test splits.",
            "components": {},
        }
        for comp, classes in self.class_map.items():
            y = y_idx_by_comp[comp]
            valid_idx = np.where(y >= 0)[0]
            if len(valid_idx) == 0:
                continue
            covered = []
            sizes = []
            empties = 0
            for i in valid_idx:
                true_lbl = classes[int(y[i])]
                pset = sets[comp][int(i)]
                covered.append(1.0 if true_lbl in pset else 0.0)
                sizes.append(len(pset))
                if not pset:
                    empties += 1
            out["components"][comp] = {
                "n_eval": int(len(valid_idx)),
                "cal_n": self.cal_sizes[comp],
                "quantile_q": self.quantiles[comp],
                "empirical_coverage": float(np.mean(covered)),
                "mean_set_size": float(np.mean(sizes)),
                "empty_set_rate": float(empties / len(valid_idx)),
            }
        return out
