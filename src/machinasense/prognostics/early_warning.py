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
        self._platt = LogisticRegression(max_iter=200, random_state=42)
        self._calibrated = False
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

    def fit(
        self,
        train_engines: list[tuple[np.ndarray, np.ndarray]],
        *,
        cal_engines: list[tuple[np.ndarray, np.ndarray]] | None = None,
    ) -> ProspectiveEarlyWarningMonitor:
        """Fit hazard model on train_engines and optional Platt calibration strictly on disjoint cal_engines."""
        xs, ys = [], []
        for X_e, rul_e in train_engines:
            xs.append(self._causal_engine_features(X_e))
            ys.append((rul_e <= self.warning_horizon_cycles).astype(np.int64))
        X_all = np.vstack(xs)
        y_all = np.concatenate(ys)
        X_s = self._scaler.fit_transform(X_all)
        self._clf.fit(X_s, y_all)
        self._fitted = True
        self._calibrated = False

        if cal_engines:
            c_logits, c_ys = [], []
            for X_e, rul_e in cal_engines:
                f_c = self._scaler.transform(self._causal_engine_features(X_e))
                c_logits.append(self._clf.decision_function(f_c))
                c_ys.append((rul_e <= self.warning_horizon_cycles).astype(np.int64))
            cl = np.concatenate(c_logits).reshape(-1, 1)
            cy = np.concatenate(c_ys)
            if len(np.unique(cy)) == 2:
                self._platt.fit(cl, cy)
                self._calibrated = True
        return self

    def score_engine(self, X_engine: np.ndarray) -> np.ndarray:
        assert self._fitted
        f = self._scaler.transform(self._causal_engine_features(X_engine))
        if self._calibrated:
            logits = self._clf.decision_function(f).reshape(-1, 1)
            return np.asarray(self._platt.predict_proba(logits)[:, 1], dtype=np.float64)
        return np.asarray(self._clf.predict_proba(f)[:, 1], dtype=np.float64)

    def evaluate_engines(self, test_engines: list[tuple[str, np.ndarray, np.ndarray]]) -> dict[str, Any]:
        """Event-level causal warning evaluation (C156 + C173 confirmation-timestamp fix).

        C173 fix: a 2-consecutive-cycle warning triggered by cycles (i, i+1) is ONLY known at
        cycle ``confirm_idx = i + 1``! Previously timestamping at ``i`` leaked 1 cycle of lead time.
        Valid detections strictly require ``0 < RUL[confirm_idx] <= 2 * warning_horizon_cycles``.
        Late confirmations (``RUL[confirm_idx] == 0``), missed engines, and early false alarms
        (``RUL[confirm_idx] > 2 * warning_horizon_cycles``) are tracked separately.
        """
        lead_times: list[float] = []
        valid_detections = 0
        missed_detections = 0
        late_detections = 0
        false_alert_engines = 0
        early_false_alerts = 0
        early_cycles_total = 0
        event_records: list[dict[str, Any]] = []
        brier_all: list[float] = []

        for eid, X_e, rul_e in test_engines:
            if len(rul_e) >= 2 and np.any(np.diff(rul_e) > 1e-6):
                raise ValueError(f"Non-monotonic RUL sequence in engine '{eid}' violates causal chronology")
            p = self.score_engine(X_e)
            y_evt = (rul_e <= self.warning_horizon_cycles).astype(np.float64)
            brier_all.append(float(np.mean((p - y_evt) ** 2)))
            alerts = p >= self.threshold
            healthy_mask = rul_e > (2 * self.warning_horizon_cycles)
            early_cycles_total += int(healthy_mask.sum())
            n_fa = int((alerts & healthy_mask).sum())
            early_false_alerts += n_fa
            if n_fa > 0:
                false_alert_engines += 1

            # Timestamp strictly at confirmation cycle confirm_idx = i + 1 (zero 1-cycle lookahead!)
            confirm_valid_idx: int | None = None
            confirm_late_idx: int | None = None
            for i in range(len(alerts) - 1):
                if alerts[i] and alerts[i + 1]:
                    confirm_idx = i + 1
                    r_conf = float(rul_e[confirm_idx])
                    if 0.0 < r_conf <= float(2 * self.warning_horizon_cycles):
                        confirm_valid_idx = confirm_idx
                        break
                    if r_conf <= 0.0 and confirm_late_idx is None:
                        confirm_late_idx = confirm_idx

            if confirm_valid_idx is not None:
                valid_detections += 1
                lt = float(rul_e[confirm_valid_idx])
                lead_times.append(lt)
                outcome = "VALID_DETECTION"
                conf_cycle = int(confirm_valid_idx + 1)
            elif confirm_late_idx is not None:
                late_detections += 1
                lt = 0.0
                outcome = "LATE_DETECTION"
                conf_cycle = int(confirm_late_idx + 1)
            else:
                missed_detections += 1
                lt = -1.0
                outcome = "MISSED_DETECTION"
                conf_cycle = -1

            event_records.append(
                {
                    "engine_id": eid,
                    "outcome": outcome,
                    "confirm_cycle": conf_cycle if conf_cycle > 0 else None,
                    "lead_time_cycles": lt if lt >= 0.0 else None,
                    "early_false_alerts": n_fa,
                }
            )

        n_eng = max(1, len(test_engines))
        return {
            "warning_horizon_cycles": self.warning_horizon_cycles,
            "threshold": self.threshold,
            "confirmation_rule": "2_consecutive_cycles_timestamped_at_2nd_cycle",
            "hazard_calibrated_on_disjoint_engines": self._calibrated,
            "n_test_engines": len(test_engines),
            "valid_detections": valid_detections,
            "late_detections": late_detections,
            "missed_detections": missed_detections,
            "detection_rate": round(valid_detections / n_eng, 4),
            "lead_time_median_cycles": round(float(np.median(lead_times)), 2) if lead_times else None,
            "lead_time_p25_cycles": round(float(np.percentile(lead_times, 25)), 2) if lead_times else None,
            "lead_time_p75_cycles": round(float(np.percentile(lead_times, 75)), 2) if lead_times else None,
            "lead_time_min_cycles": round(float(np.min(lead_times)), 2) if lead_times else None,
            "lead_time_max_cycles": round(float(np.max(lead_times)), 2) if lead_times else None,
            "false_alert_engines": false_alert_engines,
            "false_alert_engine_rate": round(false_alert_engines / n_eng, 4),
            "early_false_alert_cycles": early_false_alerts,
            "false_alert_rate_per_healthy_cycle": round(early_false_alerts / max(1, early_cycles_total), 4),
            "early_cycles_total": early_cycles_total,
            "mean_hazard_brier": round(float(np.mean(brier_all)), 5) if brier_all else None,
            "events": event_records,
            "note": "Evaluated strictly on longitudinal run-to-failure trajectories with 2nd-cycle confirmation timestamping (NOT hydraulic cycle-end diagnosis).",
        }
