"""Train-reference covariate drift & out-of-distribution scoring (C164).

Compares observed telemetry per channel against the active model bundle's train-only scaler
reference (mean, std) using standardized mean shift, variance ratio, and empirical out-of-3sigma
rate. Distinguishes covariate shift from physical fault root cause.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from machinasense.features.preprocess import ChannelScaler


def compute_channel_drift(
    telemetry_points: list[dict[str, Any]],
    scaler: ChannelScaler,
    *,
    watch_z: float = 1.5,
    shift_z: float = 3.0,
) -> dict[str, Any]:
    """Compute per-channel z-shift, spread ratio, and tail fraction vs train-only reference."""
    grouped: dict[str, list[float]] = {}
    for pt in telemetry_points:
        val = pt.get("value")
        sid = str(pt.get("sensor_id", ""))
        if val is None or not sid:
            continue
        fv = float(val)
        if math.isfinite(fv):
            grouped.setdefault(sid, []).append(fv)

    if not grouped:
        return {
            "status": "NO_DATA",
            "reference_hash": scaler.fit_hash(),
            "channels": [],
            "max_abs_z_shift": 0.0,
            "n_shifted_channels": 0,
            "note": "No finite telemetry points available for drift comparison; shift is NOT fault root cause.",
        }

    channels_out: list[dict[str, Any]] = []
    max_z = 0.0
    n_shifted = 0
    n_watch = 0

    for ch in sorted(grouped.keys()):
        if ch not in scaler.means or ch not in scaler.stds:
            continue
        arr = np.asarray(grouped[ch], dtype=np.float64)
        mu_ref = float(scaler.means[ch])
        sd_ref = max(1e-6, float(scaler.stds[ch]))
        z_shift = float((arr.mean() - mu_ref) / sd_ref)
        abs_z = abs(z_shift)
        std_ratio = float(arr.std() / sd_ref) if arr.size > 1 else 0.0
        tail_frac = float((np.abs((arr - mu_ref) / sd_ref) > 3.0).mean())
        if abs_z >= shift_z or tail_frac >= 0.25:
            ch_status = "SHIFT_DETECTED"
            n_shifted += 1
        elif abs_z >= watch_z or tail_frac >= 0.10:
            ch_status = "WATCH"
            n_watch += 1
        else:
            ch_status = "NORMAL"
        max_z = max(max_z, abs_z)
        channels_out.append(
            {
                "channel": ch,
                "n_samples": int(arr.size),
                "ref_mean": round(mu_ref, 4),
                "ref_std": round(sd_ref, 4),
                "obs_mean": round(float(arr.mean()), 4),
                "z_shift": round(z_shift, 4),
                "std_ratio": round(std_ratio, 4),
                "out_of_3sigma_frac": round(tail_frac, 4),
                "status": ch_status,
            }
        )

    overall = "SHIFT_DETECTED" if n_shifted > 0 else ("WATCH" if n_watch > 0 else ("NORMAL" if channels_out else "NO_MATCHING_CHANNELS"))
    return {
        "status": overall,
        "reference_hash": scaler.fit_hash(),
        "max_abs_z_shift": round(max_z, 4),
        "n_shifted_channels": n_shifted,
        "n_watch_channels": n_watch,
        "channels": channels_out,
        "note": "Train-reference covariate shift indicator only; does NOT assert physical fault causality or early warning.",
    }
