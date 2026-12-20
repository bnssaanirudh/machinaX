"""Training-reference distribution shift detector with cal-only thresholds (C73)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass
class FeatureShiftDetector:
    """Lightweight diagonal z-shift + max-KS shift monitor calibrated strictly on train/val/cal."""

    train_mean: np.ndarray
    train_std: np.ndarray
    threshold: float
    train_ref_sorted: np.ndarray  # subsampled sorted train columns for fast KS

    @classmethod
    def fit(
        cls,
        X_train: np.ndarray,
        X_cal: np.ndarray,
        *,
        false_alarm_quantile: float = 0.95,
        max_ref_rows: int = 400,
    ) -> FeatureShiftDetector:
        mu = np.mean(X_train, axis=0)
        sd = np.std(X_train, axis=0)
        sd = np.where(sd < 1e-6, 1.0, sd)
        step = max(1, len(X_train) // max_ref_rows)
        ref = np.sort(X_train[::step], axis=0)
        # Calibrate threshold strictly on in-distribution calibration scores (never test!)
        cal_scores = [cls._point_score(row, mu, sd) for row in X_cal]
        thr = float(np.quantile(cal_scores, false_alarm_quantile)) if cal_scores else 3.0
        return cls(train_mean=mu, train_std=sd, threshold=thr, train_ref_sorted=ref)

    @staticmethod
    def _point_score(x: np.ndarray, mu: np.ndarray, sd: np.ndarray) -> float:
        z = np.abs((x - mu) / sd)
        return float(np.sqrt(np.mean(z * z)))

    def score_batch(self, X: np.ndarray) -> tuple[float, float, bool]:
        """Return ``(rms_z_distance, max_feature_ks, shift_detected)``."""
        if len(X) == 0:
            return 0.0, 0.0, False
        z_scores = np.array([self._point_score(row, self.train_mean, self.train_std) for row in X])
        mean_z = float(np.mean(z_scores))
        # Fast max 2-sample KS across feature columns
        n_ref = self.train_ref_sorted.shape[0]
        n_cur = X.shape[0]
        max_ks = 0.0
        for j in range(X.shape[1]):
            ref_col = self.train_ref_sorted[:, j]
            cur_col = np.sort(X[:, j])
            merged = np.concatenate([ref_col, cur_col])
            cdf_ref = np.searchsorted(ref_col, merged, side="right") / float(n_ref)
            cdf_cur = np.searchsorted(cur_col, merged, side="right") / float(n_cur)
            ks = float(np.max(np.abs(cdf_ref - cdf_cur)))
            if ks > max_ks:
                max_ks = ks
        return mean_z, max_ks, bool(mean_z > self.threshold)

    def evaluate_delay_and_power(
        self,
        stream_windows: list[np.ndarray],
        shift_start_idx: int,
    ) -> dict[str, Any]:
        """Measure false alarm rate before shift, detection delay after shift, and power."""
        fa = 0
        pre = 0
        det = 0
        post = 0
        first_det_delay: int | None = None
        for idx, win in enumerate(stream_windows):
            z, ks, flag = self.score_batch(win)
            if idx < shift_start_idx:
                pre += 1
                if flag:
                    fa += 1
            else:
                post += 1
                if flag:
                    det += 1
                    if first_det_delay is None:
                        first_det_delay = idx - shift_start_idx
        return {
            "threshold": self.threshold,
            "pre_shift_windows": pre,
            "post_shift_windows": post,
            "false_alarm_rate": float(fa / max(1, pre)),
            "detection_power": float(det / max(1, post)),
            "detection_delay_windows": first_det_delay,
        }
