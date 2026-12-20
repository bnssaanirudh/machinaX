"""Train-only per-channel scaling and deterministic statistical feature extraction (C07)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from machinasense.hashing import sha256_canonical
from machinasense.schemas import FORBIDDEN_LEAKAGE_KEYS

FEATURE_STATS: tuple[str, ...] = (
    "mean",
    "std",
    "min",
    "max",
    "q10",
    "q25",
    "q50",
    "q75",
    "q90",
    "rms",
    "slope",
    "iqr",
    "valid_fraction",
    "missing_indicator",
)


@dataclass
class ChannelScaler:
    """Per-channel mean/std scaler fitted strictly on training valid (unmasked) samples."""

    channel_order: tuple[str, ...]
    means: dict[str, float]
    stds: dict[str, float]
    fitted_on_ids_hash: str
    eps: float = 1e-6

    def fit_hash(self) -> str:
        return sha256_canonical(
            {
                "channel_order": list(self.channel_order),
                "means": {k: round(float(v), 10) for k, v in self.means.items()},
                "stds": {k: round(float(v), 10) for k, v in self.stds.items()},
                "fitted_on_ids_hash": self.fitted_on_ids_hash,
                "eps": self.eps,
            }
        )

    @classmethod
    def fit(
        cls,
        channel_arrays: dict[str, np.ndarray],
        channel_masks: dict[str, np.ndarray],
        train_indices: list[int],
        train_ids: list[str],
        channel_order: tuple[str, ...],
        eps: float = 1e-6,
    ) -> ChannelScaler:
        leak = set(channel_order).intersection(FORBIDDEN_LEAKAGE_KEYS)
        if leak:
            raise ValueError(f"Target leakage key detected in channel_order: {sorted(leak)}")
        if len(train_indices) == 0:
            raise ValueError("Cannot fit ChannelScaler on empty train_indices")
        means: dict[str, float] = {}
        stds: dict[str, float] = {}
        idx_arr = np.asarray(train_indices, dtype=int)
        for ch in channel_order:
            vals = channel_arrays[ch][idx_arr].astype(np.float64)
            mask = channel_masks[ch][idx_arr] & np.isfinite(vals)
            valid = vals[mask]
            if valid.size == 0:
                means[ch] = 0.0
                stds[ch] = 1.0
            else:
                means[ch] = float(np.mean(valid))
                s = float(np.std(valid))
                stds[ch] = s if s > eps else 1.0
        return cls(
            channel_order=channel_order,
            means=means,
            stds=stds,
            fitted_on_ids_hash=sha256_canonical(sorted(train_ids)),
            eps=eps,
        )

    def transform_channels(
        self,
        channel_arrays: dict[str, np.ndarray],
        channel_masks: dict[str, np.ndarray],
        indices: list[int] | None = None,
    ) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
        """Standardize channels using train-only stats; masked entries become 0.0."""
        out_arr: dict[str, np.ndarray] = {}
        out_mask: dict[str, np.ndarray] = {}
        for ch in self.channel_order:
            raw = channel_arrays[ch] if indices is None else channel_arrays[ch][indices]
            msk = channel_masks[ch] if indices is None else channel_masks[ch][indices]
            valid_msk = msk & np.isfinite(raw)
            mu = self.means[ch]
            sd = self.stds[ch]
            safe_raw = np.where(valid_msk, raw, mu)
            scaled = ((safe_raw.astype(np.float64) - mu) / sd).astype(np.float32)
            scaled = np.where(valid_msk, scaled, 0.0).astype(np.float32)
            out_arr[ch] = scaled
            out_mask[ch] = valid_msk.astype(bool)
        return out_arr, out_mask

    def to_dict(self) -> dict[str, Any]:
        return {
            "channel_order": list(self.channel_order),
            "means": dict(self.means),
            "stds": dict(self.stds),
            "fitted_on_ids_hash": self.fitted_on_ids_hash,
            "eps": self.eps,
            "fit_hash": self.fit_hash(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChannelScaler:
        scaler = cls(
            channel_order=tuple(data["channel_order"]),
            means={k: float(v) for k, v in data["means"].items()},
            stds={k: float(v) for k, v in data["stds"].items()},
            fitted_on_ids_hash=str(data["fitted_on_ids_hash"]),
            eps=float(data.get("eps", 1e-6)),
        )
        if "fit_hash" in data and data["fit_hash"] != scaler.fit_hash():
            raise ValueError("ChannelScaler integrity hash mismatch")
        return scaler


def _linear_slope(values: np.ndarray, positions: np.ndarray) -> float:
    if values.size < 2:
        return 0.0
    x = positions.astype(np.float64)
    x_c = x - x.mean()
    denom = float(np.dot(x_c, x_c))
    if denom < 1e-12:
        return 0.0
    y_c = values.astype(np.float64) - float(values.mean())
    return float(np.dot(x_c, y_c) / denom)


def extract_statistical_features(
    channel_arrays: dict[str, np.ndarray],
    channel_masks: dict[str, np.ndarray],
    channel_order: tuple[str, ...],
    indices: list[int] | None = None,
) -> tuple[np.ndarray, list[str]]:
    """Extract per-channel statistical summaries + missing indicators.

    Handles all-missing channels cleanly by setting stats to 0.0, valid_fraction=0.0,
    and missing_indicator=1.0.
    """
    leak = set(channel_order).intersection(FORBIDDEN_LEAKAGE_KEYS)
    if leak:
        raise ValueError(f"Target leakage key detected in features: {sorted(leak)}")

    first_ch = channel_order[0]
    n_samples = len(indices) if indices is not None else channel_arrays[first_ch].shape[0]
    n_feats = len(channel_order) * len(FEATURE_STATS)
    feat_names = [f"{ch}__{st}" for ch in channel_order for st in FEATURE_STATS]
    out = np.zeros((n_samples, n_feats), dtype=np.float32)

    col_offset = 0
    for ch in channel_order:
        mat = channel_arrays[ch] if indices is None else channel_arrays[ch][indices]
        msk = channel_masks[ch] if indices is None else channel_masks[ch][indices]
        length = mat.shape[1]
        t_pos = np.linspace(0.0, 1.0, length, dtype=np.float64)
        for row_i in range(n_samples):
            valid_mask = msk[row_i] & np.isfinite(mat[row_i])
            valid_frac = float(valid_mask.sum()) / float(length) if length > 0 else 0.0
            if not valid_mask.any():
                # stats remain 0.0; valid_fraction=0.0; missing_indicator=1.0
                out[row_i, col_offset + 12] = 0.0
                out[row_i, col_offset + 13] = 1.0
                continue
            vals = mat[row_i][valid_mask].astype(np.float64)
            q10, q25, q50, q75, q90 = np.quantile(vals, [0.10, 0.25, 0.50, 0.75, 0.90])
            out[row_i, col_offset + 0] = float(np.mean(vals))
            out[row_i, col_offset + 1] = float(np.std(vals))
            out[row_i, col_offset + 2] = float(np.min(vals))
            out[row_i, col_offset + 3] = float(np.max(vals))
            out[row_i, col_offset + 4] = float(q10)
            out[row_i, col_offset + 5] = float(q25)
            out[row_i, col_offset + 6] = float(q50)
            out[row_i, col_offset + 7] = float(q75)
            out[row_i, col_offset + 8] = float(q90)
            out[row_i, col_offset + 9] = float(np.sqrt(np.mean(vals * vals)))
            out[row_i, col_offset + 10] = _linear_slope(vals, t_pos[valid_mask])
            out[row_i, col_offset + 11] = float(q75 - q25)
            out[row_i, col_offset + 12] = valid_frac
            out[row_i, col_offset + 13] = 1.0 if valid_frac < 1.0 else 0.0
        col_offset += len(FEATURE_STATS)
    return out, feat_names


@dataclass
class TabularPreprocessor:
    """Train-only feature standardization wrapper for statistical feature matrices."""

    mean: np.ndarray
    std: np.ndarray
    feature_names: list[str]
    fitted_on_ids_hash: str
    eps: float = 1e-6

    def fit_hash(self) -> str:
        return sha256_canonical(
            {
                "feature_names": self.feature_names,
                "mean": [round(float(x), 8) for x in self.mean.tolist()],
                "std": [round(float(x), 8) for x in self.std.tolist()],
                "fitted_on_ids_hash": self.fitted_on_ids_hash,
            }
        )

    @classmethod
    def fit(
        cls,
        X_train: np.ndarray,
        feature_names: list[str],
        train_ids: list[str],
        eps: float = 1e-6,
    ) -> TabularPreprocessor:
        for name in feature_names:
            base = name.split("__")[0]
            if base in FORBIDDEN_LEAKAGE_KEYS:
                raise ValueError(f"Target leakage column detected: {name}")
        mean = np.nanmean(X_train, axis=0).astype(np.float64)
        mean = np.nan_to_num(mean, nan=0.0)
        std = np.nanstd(X_train, axis=0).astype(np.float64)
        std = np.where(~np.isfinite(std) | (std < eps), 1.0, std)
        return cls(
            mean=mean,
            std=std,
            feature_names=list(feature_names),
            fitted_on_ids_hash=sha256_canonical(sorted(train_ids)),
            eps=eps,
        )

    def transform(self, X: np.ndarray) -> np.ndarray:
        safe = np.where(np.isfinite(X), X, self.mean)
        return ((safe.astype(np.float64) - self.mean) / self.std).astype(np.float32)
