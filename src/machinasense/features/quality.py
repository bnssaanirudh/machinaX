"""Sensor signal quality metrics & train/val-calibrated quality thresholds (C22)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass
class ChannelQualityBounds:
    """Range and flatline bounds calibrated strictly on train/validation healthy observations."""

    low: float
    high: float
    sat_low: float
    sat_high: float
    min_std: float
    max_missing_frac: float = 0.5


@dataclass
class QualityMonitor:
    """Computes per-channel and cycle-level signal quality vectors & flags."""

    channel_order: tuple[str, ...]
    bounds: dict[str, ChannelQualityBounds]
    max_timestamp_jitter_ratio: float = 0.25

    @classmethod
    def fit_from_train(
        cls,
        raw_arrays: dict[str, np.ndarray],
        raw_masks: dict[str, np.ndarray],
        train_indices: list[int],
        channel_order: tuple[str, ...],
        *,
        range_margin_iqr: float = 3.0,
        flatline_quantile: float = 0.01,
    ) -> QualityMonitor:
        bounds: dict[str, ChannelQualityBounds] = {}
        idx = np.asarray(train_indices, dtype=int)
        for ch in channel_order:
            mat = raw_arrays[ch][idx].astype(np.float64)
            msk = raw_masks[ch][idx] & np.isfinite(mat)
            valid = mat[msk]
            if valid.size == 0:
                bounds[ch] = ChannelQualityBounds(-1e6, 1e6, -1e6, 1e6, 1e-9)
                continue
            q01, q25, q75, q99 = np.quantile(valid, [0.01, 0.25, 0.75, 0.99])
            iqr = max(float(q75 - q25), 1e-6)
            lo = float(np.min(valid)) - range_margin_iqr * iqr
            hi = float(np.max(valid)) + range_margin_iqr * iqr
            # Per-cycle std distribution for flatline detection
            cyc_stds = []
            for r in range(mat.shape[0]):
                v = mat[r][msk[r]]
                if v.size >= 2:
                    cyc_stds.append(float(np.std(v)))
            min_std = max(1e-8, 0.05 * float(np.quantile(cyc_stds, flatline_quantile))) if cyc_stds else 1e-8
            bounds[ch] = ChannelQualityBounds(
                low=lo,
                high=hi,
                sat_low=float(q01 - 0.5 * iqr),
                sat_high=float(q99 + 0.5 * iqr),
                min_std=min_std,
            )
        return cls(channel_order=channel_order, bounds=bounds)

    def score_cycle(
        self,
        raw_channels: dict[str, np.ndarray],
        masks: dict[str, np.ndarray],
        timestamps: dict[str, np.ndarray] | None = None,
    ) -> tuple[np.ndarray, dict[str, Any]]:
        """Return (quality_vector[C, 6], detailed summary dict).

        Features per channel in quality_vector:
          [valid_frac, missing_frac, clipping_frac, flatline_flag, out_of_range_frac, ts_jitter_ratio]
        """
        q_mat = np.zeros((len(self.channel_order), 6), dtype=np.float32)
        per_ch: dict[str, dict[str, Any]] = {}
        all_missing = True
        flags: list[str] = []

        for i, ch in enumerate(self.channel_order):
            x = np.asarray(raw_channels[ch], dtype=np.float64)
            m = np.asarray(masks[ch], dtype=bool) & np.isfinite(x)
            n = max(1, x.size)
            valid_frac = float(m.sum()) / float(n)
            missing_frac = 1.0 - valid_frac
            b = self.bounds[ch]

            ts_jitter = 0.0
            if timestamps is not None and ch in timestamps and len(timestamps[ch]) >= 3:
                dt = np.diff(np.asarray(timestamps[ch], dtype=np.float64))
                med_dt = float(np.median(dt))
                if med_dt > 0:
                    ts_jitter = float(np.max(np.abs(dt - med_dt)) / med_dt)

            if valid_frac == 0.0:
                clip_frac = 0.0
                flatline = 1.0
                oor_frac = 0.0
                ch_flags = ["ALL_MISSING"]
            else:
                all_missing = False
                v = x[m]
                # Clipping/saturation: values stuck at exact min/max extremes (>=3 repeats) or beyond saturation bounds
                if v.size >= 4:
                    at_hi = np.sum(np.isclose(v, np.max(v), rtol=0.0, atol=1e-9))
                    at_lo = np.sum(np.isclose(v, np.min(v), rtol=0.0, atol=1e-9))
                    stuck_extremes = (at_hi if at_hi >= 3 else 0) + (at_lo if at_lo >= 3 else 0)
                    sat_count = np.sum((v < b.sat_low) | (v > b.sat_high))
                    clip_frac = float(min(1.0, max(stuck_extremes, sat_count) / v.size))
                else:
                    clip_frac = 0.0
                flatline = 1.0 if (v.size >= 2 and float(np.std(v)) < b.min_std) else 0.0
                oor_frac = float(np.mean((v < b.low) | (v > b.high)))
                ch_flags = []
                if missing_frac > b.max_missing_frac:
                    ch_flags.append("HIGH_MISSINGNESS")
                if clip_frac > 0.25:
                    ch_flags.append("CLIPPING_OR_SATURATION")
                if flatline > 0.5:
                    ch_flags.append("FLATLINE")
                if oor_frac > 0.05:
                    ch_flags.append("OUT_OF_RANGE")
                if ts_jitter > self.max_timestamp_jitter_ratio:
                    ch_flags.append("TIMESTAMP_IRREGULARITY")

            q_mat[i] = [valid_frac, missing_frac, clip_frac, flatline, oor_frac, min(10.0, ts_jitter)]
            per_ch[ch] = {
                "valid_fraction": valid_frac,
                "missing_fraction": missing_frac,
                "clipping_fraction": clip_frac,
                "flatline": bool(flatline > 0.5),
                "out_of_range_fraction": oor_frac,
                "timestamp_jitter_ratio": ts_jitter,
                "flags": ch_flags,
            }
            for fl in ch_flags:
                flags.append(f"{ch}:{fl}")

        mean_valid = float(np.mean(q_mat[:, 0]))
        n_degraded = sum(1 for v in per_ch.values() if v["flags"])
        summary = {
            "all_missing": all_missing,
            "mean_valid_fraction": mean_valid,
            "n_channels_total": len(self.channel_order),
            "n_channels_flagged": n_degraded,
            "flags": flags,
            "per_channel": per_ch,
        }
        return q_mat, summary

    def score_batch(
        self,
        raw_arrays: dict[str, np.ndarray],
        masks: dict[str, np.ndarray],
        indices: list[int],
    ) -> tuple[np.ndarray, list[dict[str, Any]]]:
        """Return quality tensor (N, C, 6) and list of quality summary dicts."""
        q_batch = np.zeros((len(indices), len(self.channel_order), 6), dtype=np.float32)
        summaries: list[dict[str, Any]] = []
        for out_i, row_i in enumerate(indices):
            ch_dict = {ch: raw_arrays[ch][row_i] for ch in self.channel_order}
            mk_dict = {ch: masks[ch][row_i] for ch in self.channel_order}
            q_mat, sm = self.score_cycle(ch_dict, mk_dict)
            q_batch[out_i] = q_mat
            summaries.append(sm)
        return q_batch, summaries
