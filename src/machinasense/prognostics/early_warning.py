"""Genuine longitudinal early-warning & hazard estimator (C119).

Strictly for longitudinal run-to-failure trajectories (e.g. NASA C-MAPSS, bearing RUL runs).
NEVER applied to contemporaneous cycle-end hydraulic classification.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler


class ProspectiveEarlyWarningMonitor:
    """Causal per-engine anomaly scorer & horizon warning evaluator.

    Computes healthy-baseline Mahalanobis-lite standardized drift strictly using each engine's
    earliest observed ``baseline_cycles`` (zero future data!). Fits a calibrated hazard classifier
    predicting ``RUL <= warning_horizon_cycles`` strictly on training engines.
    """

    def __init__(self, *, warning_horizon_cycles: int = 30, baseline_cycles: int = 15, threshold: float = 0.5) -> None:
        self.warning_horizon_cycles = warning_horizon_cycles
        self.baseline_cycles = baseline_cycles
        self.threshold = threshold
        self._scaler = StandardScaler()
        self._clf = LogisticRegression(max_iter=500, class_weight="balanced", random_state=42)
        self._fitted = False

    def _causal_engine_features(self, X_engine: np.ndarray) -> np.ndarray:
        """For each cycle t, append drift from engine's own first min(t+1, baseline_cycles) cycles."""
        n, d = X_engine.shape
        out = np.zeros((n, d * 2), dtype=np.float32)
        for t in range(n):
            k = min(t + 1, self.baseline_cycles)
            base_mu = np.mean(X_engine[:k], axis=0)
            out[t, :d] = X_engine[t]
            out[t, d:] = X_engine[t] - base_mu
        return out

    def fit(self, train_engines: list[tuple[np.ndarray, np.ndarray]]) -> ProspectiveEarlyWarningMonitor:
        xs, ys = [], []
        for X_e, rul_e in train_engines:
            xs.append(self._causal_engine_features(X_e))
            ys.append((rul_e <= self.warning_horizon_cycles).astype(np.int64))
        X_all = np.vstack(xs)
        y_all = np.concatenate(ys)
        X_s = self._scaler.fit_transform(X_all)
        self._clf.fit(X_s, y_all)
        self._fitted = True
        return self

    def score_engine(self, X_engine: np.ndarray) -> np.ndarray:
        assert self._fitted
        f = self._causal_engine_features(X_engine)
        return np.asarray(self._clf.predict_proba(self._scaler.transform(f))[:, 1], dtype=np.float64)

    def evaluate_engines(self, test_engines: list[tuple[str, np.ndarray, np.ndarray]]) -> dict[str, Any]:
        """Compute lead time (cycles before failure), detection rate, and early false alerts per engine.

        C156 fix: previously ``or first_idx is not None and float(rul_e[first_idx]) > 0`` counted
        ANY early false alarm (even at RUL=250 >> 2*horizon) as a true detection with inflated lead
        time. A valid prospective detection MUST occur within ``0 < RUL <= 2 * warning_horizon_cycles``
        on a strictly non-increasing RUL trajectory.
        """
        lead_times: list[float] = []
        detected = 0
        false_alert_engines = 0
        early_false_alerts = 0
        early_cycles_total = 0

        for eid, X_e, rul_e in test_engines:
            if len(rul_e) >= 2 and np.any(np.diff(rul_e) > 1e-6):
                raise ValueError(f"Non-monotonic RUL sequence in engine '{eid}' violates causal chronology")
            p = self.score_engine(X_e)
            alerts = p >= self.threshold
            # False alerts strictly when true RUL > 2 * warning_horizon
            healthy_mask = rul_e > (2 * self.warning_horizon_cycles)
            early_cycles_total += int(healthy_mask.sum())
            n_fa = int((alerts & healthy_mask).sum())
            early_false_alerts += n_fa
            if n_fa > 0:
                false_alert_engines += 1
            # First sustained warning (2 consecutive cycles) strictly inside the valid lead window
            first_valid_idx: int | None = None
            for i in range(len(alerts) - 1):
                if alerts[i] and alerts[i + 1] and 0.0 < float(rul_e[i]) <= float(2 * self.warning_horizon_cycles):
                    first_valid_idx = i
                    break
            if first_valid_idx is not None:
                detected += 1
                lead_times.append(float(rul_e[first_valid_idx]))

        n_eng = max(1, len(test_engines))
        return {
            "warning_horizon_cycles": self.warning_horizon_cycles,
            "threshold": self.threshold,
            "n_test_engines": len(test_engines),
            "detection_rate": round(detected / n_eng, 4),
            "lead_time_median_cycles": round(float(np.median(lead_times)), 2) if lead_times else None,
            "lead_time_p25_cycles": round(float(np.percentile(lead_times, 25)), 2) if lead_times else None,
            "lead_time_p75_cycles": round(float(np.percentile(lead_times, 75)), 2) if lead_times else None,
            "false_alert_engine_rate": round(false_alert_engines / n_eng, 4),
            "false_alert_rate_per_healthy_cycle": round(early_false_alerts / max(1, early_cycles_total), 4),
            "early_cycles_total": early_cycles_total,
            "note": "Evaluated strictly on longitudinal run-to-failure trajectories with causal baseline window (NOT hydraulic cycle-end diagnosis).",
        }
