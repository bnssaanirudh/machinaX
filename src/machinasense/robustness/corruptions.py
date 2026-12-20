"""Deterministic sensor corruption & compound failure suite (C27, C75).

All generated perturbations are strictly labeled ``artificial_corruption=True``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass(frozen=True)
class CorruptionSpec:
    name: str
    kind: str
    severity: float
    seed: int = 42
    channels: tuple[str, ...] = ()
    artificial_corruption: bool = True

    def metadata(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "severity": self.severity,
            "seed": self.seed,
            "channels": list(self.channels),
            "artificial_corruption": True,
        }


def apply_corruption(
    channel_arrays: dict[str, np.ndarray],
    channel_masks: dict[str, np.ndarray],
    spec: CorruptionSpec,
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray], dict[str, Any]]:
    """Apply a deterministic corruption without mutating inputs.

    Supported kinds:
    - ``missing_channel``: drop ``severity`` fraction of channels (or explicit ``spec.channels``)
    - ``packet_drop``: random independent missing samples at probability ``severity``
    - ``additive_noise``: zero-mean Gaussian noise with std = ``severity`` (on standardized scale)
    - ``clipping``: hard clip to [-clip, +clip] where clip = max(0.2, 2.5 - 2.0 * severity)
    - ``bias_drift``: linear ramp bias ending at ``+severity`` across each cycle
    - ``stuck_value``: freeze channel to initial sample value for ``severity`` fraction of samples
    - ``burst_loss``: contiguous missing burst spanning ``severity`` fraction of cycle
    - ``timestamp_jitter``: resample/shift values slightly to simulate jittered sampling
    - ``compound_multi``: combine multi-channel drop + bias drift + burst loss + noise
    - ``all_missing``: drop 100% of samples across all channels (safety abstention test)
    """
    rng = np.random.default_rng(spec.seed)
    out_x = {k: v.astype(np.float32).copy() for k, v in channel_arrays.items()}
    out_m = {k: v.astype(bool).copy() for k, v in channel_masks.items()}
    all_chs = list(out_x.keys())
    sev = float(np.clip(spec.severity, 0.0, 1.0)) if spec.kind in {
        "missing_channel", "packet_drop", "stuck_value", "burst_loss", "all_missing"
    } else float(spec.severity)

    chosen_chs = list(spec.channels) if spec.channels else []
    if spec.kind == "missing_channel":
        if not chosen_chs:
            n_drop = max(1, int(round(sev * len(all_chs)))) if sev > 0 else 0
            chosen_chs = sorted(rng.choice(all_chs, size=min(n_drop, len(all_chs)), replace=False).tolist())
        for ch in chosen_chs:
            out_x[ch][:] = 0.0
            out_m[ch][:] = False

    elif spec.kind == "all_missing":
        chosen_chs = list(all_chs)
        for ch in all_chs:
            out_x[ch][:] = 0.0
            out_m[ch][:] = False

    elif spec.kind == "packet_drop":
        targets = chosen_chs or all_chs
        for ch in targets:
            drop = rng.random(out_x[ch].shape) < sev
            out_m[ch] &= ~drop
            out_x[ch] = np.where(out_m[ch], out_x[ch], 0.0)

    elif spec.kind == "additive_noise":
        targets = chosen_chs or all_chs
        for ch in targets:
            noise = rng.normal(0.0, abs(sev), size=out_x[ch].shape).astype(np.float32)
            out_x[ch] = np.where(out_m[ch], out_x[ch] + noise, 0.0)

    elif spec.kind == "clipping":
        targets = chosen_chs or all_chs
        bound = max(0.25, 2.5 - 2.0 * min(1.0, abs(sev)))
        for ch in targets:
            out_x[ch] = np.where(out_m[ch], np.clip(out_x[ch], -bound, bound), 0.0)

    elif spec.kind == "bias_drift":
        targets = chosen_chs or all_chs
        for ch in targets:
            length = out_x[ch].shape[1]
            ramp = np.linspace(0.0, sev, length, dtype=np.float32)[None, :]
            out_x[ch] = np.where(out_m[ch], out_x[ch] + ramp, 0.0)

    elif spec.kind == "stuck_value":
        targets = chosen_chs or all_chs
        for ch in targets:
            length = out_x[ch].shape[1]
            start = max(0, int(round((1.0 - sev) * length)))
            if start < length:
                frozen = out_x[ch][:, max(0, start - 1) : max(1, start)]
                out_x[ch][:, start:] = frozen

    elif spec.kind == "burst_loss":
        targets = chosen_chs or all_chs
        for ch in targets:
            length = out_x[ch].shape[1]
            burst_len = max(1, int(round(sev * length)))
            for row_i in range(out_x[ch].shape[0]):
                start = int(rng.integers(0, max(1, length - burst_len + 1)))
                out_m[ch][row_i, start : start + burst_len] = False
                out_x[ch][row_i, start : start + burst_len] = 0.0

    elif spec.kind == "timestamp_jitter":
        targets = chosen_chs or all_chs
        for ch in targets:
            length = out_x[ch].shape[1]
            shift_max = max(1, int(round(abs(sev) * length * 0.1)))
            for row_i in range(out_x[ch].shape[0]):
                shift = int(rng.integers(-shift_max, shift_max + 1))
                out_x[ch][row_i] = np.roll(out_x[ch][row_i], shift)
                out_m[ch][row_i] = np.roll(out_m[ch][row_i], shift)

    elif spec.kind == "compound_multi":
        # Correlated multi-channel dropout + slow bias + burst loss + noise
        n_drop = max(1, int(round(min(0.6, abs(sev) * 0.4) * len(all_chs))))
        drop_chs = sorted(rng.choice(all_chs, size=n_drop, replace=False).tolist())
        chosen_chs = drop_chs
        for ch in drop_chs:
            out_x[ch][:] = 0.0
            out_m[ch][:] = False
        rem = [c for c in all_chs if c not in drop_chs]
        for ch in rem:
            length = out_x[ch].shape[1]
            ramp = np.linspace(0.0, 0.5 * sev, length, dtype=np.float32)[None, :]
            noise = rng.normal(0.0, 0.25 * abs(sev), size=out_x[ch].shape).astype(np.float32)
            out_x[ch] = np.where(out_m[ch], out_x[ch] + ramp + noise, 0.0)
            blen = max(1, int(round(min(0.4, 0.2 * abs(sev)) * length)))
            for r in range(out_x[ch].shape[0]):
                s0 = int(rng.integers(0, max(1, length - blen + 1)))
                out_m[ch][r, s0 : s0 + blen] = False
                out_x[ch][r, s0 : s0 + blen] = 0.0
    else:
        raise ValueError(f"Unknown corruption kind '{spec.kind}'")

    meta = spec.metadata()
    meta["affected_channels"] = chosen_chs or all_chs
    meta["overall_valid_fraction"] = float(
        np.mean([float(m.mean()) for m in out_m.values()])
    )
    return out_x, out_m, meta


DEFAULT_CORRUPTION_SUITE: tuple[CorruptionSpec, ...] = (
    CorruptionSpec("missing_2ch", "missing_channel", 2.0 / 17.0, seed=101, channels=("PS1", "VS1")),
    CorruptionSpec("missing_6ch", "missing_channel", 6.0 / 17.0, seed=102),
    CorruptionSpec("packet_drop_30", "packet_drop", 0.30, seed=103),
    CorruptionSpec("noise_0_5", "additive_noise", 0.50, seed=104),
    CorruptionSpec("noise_1_2", "additive_noise", 1.20, seed=105),
    CorruptionSpec("clipping_0_7", "clipping", 0.70, seed=106),
    CorruptionSpec("bias_drift_1_0", "bias_drift", 1.00, seed=107),
    CorruptionSpec("stuck_50pct", "stuck_value", 0.50, seed=108),
    CorruptionSpec("burst_loss_40pct", "burst_loss", 0.40, seed=109),
    CorruptionSpec("ts_jitter_1_0", "timestamp_jitter", 1.00, seed=110),
    CorruptionSpec("compound_sev_0_8", "compound_multi", 0.80, seed=111),
    CorruptionSpec("all_missing", "all_missing", 1.00, seed=112),
)
