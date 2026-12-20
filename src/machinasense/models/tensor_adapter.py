"""Multirate tensor adapter with anti-aliased resampling, masks, and deterministic loaders (C11)."""

from __future__ import annotations

from dataclasses import dataclass
from math import gcd

import numpy as np
import torch
from scipy.signal import resample_poly
from torch.utils.data import DataLoader, Dataset


def antialias_resample_1d(
    values: np.ndarray,
    mask: np.ndarray,
    target_len: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Resample a single 1D channel to ``target_len`` using polyphase anti-aliasing.

    Invalid (masked) samples are interpolated linearly from valid neighbors before filtering
    (or zero-filled when all missing), and validity masks are conservative-resampled so
    missing segments remain masked ``False``.
    """
    src_len = values.shape[0]
    if src_len == target_len:
        valid = mask & np.isfinite(values)
        return np.where(valid, values, 0.0).astype(np.float32), valid.astype(bool)

    valid = mask & np.isfinite(values)
    if not valid.any():
        return np.zeros(target_len, dtype=np.float32), np.zeros(target_len, dtype=bool)

    # Fill gaps cleanly before anti-aliased filtering so NaN never contaminates valid neighbors
    filled = values.astype(np.float64).copy()
    if not valid.all():
        x_all = np.arange(src_len, dtype=np.float64)
        x_val = x_all[valid]
        y_val = filled[valid]
        filled = np.interp(x_all, x_val, y_val)

    g = gcd(target_len, src_len)
    up = target_len // g
    down = src_len // g
    if up <= 64 and down <= 64:
        resampled = resample_poly(filled, up, down)[:target_len]
        if resampled.shape[0] < target_len:
            resampled = np.pad(resampled, (0, target_len - resampled.shape[0]), mode="edge")
    else:
        x_src = np.linspace(0.0, 1.0, src_len, dtype=np.float64)
        x_dst = np.linspace(0.0, 1.0, target_len, dtype=np.float64)
        resampled = np.interp(x_dst, x_src, filled)

    # Nearest-bin conservative mask aggregation
    edges = np.linspace(0, src_len, target_len + 1)
    dst_mask = np.zeros(target_len, dtype=bool)
    for i in range(target_len):
        lo = int(np.floor(edges[i]))
        hi = max(lo + 1, int(np.ceil(edges[i + 1])))
        hi = min(src_len, hi)
        dst_mask[i] = bool(valid[lo:hi].mean() >= 0.5)

    out = np.where(dst_mask, resampled, 0.0).astype(np.float32)
    return out, dst_mask


def build_multirate_tensors(
    channel_arrays: dict[str, np.ndarray],
    channel_masks: dict[str, np.ndarray],
    channel_order: tuple[str, ...],
    indices: list[int],
    *,
    target_len: int | None = None,
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
    """Build native-rate or anti-aliased unified-length float32 tensors + bool masks."""
    out_x: dict[str, np.ndarray] = {}
    out_m: dict[str, np.ndarray] = {}
    for ch in channel_order:
        mat = channel_arrays[ch][indices]
        msk = channel_masks[ch][indices]
        if target_len is None or mat.shape[1] == target_len:
            valid = msk & np.isfinite(mat)
            out_x[ch] = np.where(valid, mat, 0.0).astype(np.float32)
            out_m[ch] = valid.astype(bool)
        else:
            rx = np.zeros((len(indices), target_len), dtype=np.float32)
            rm = np.zeros((len(indices), target_len), dtype=bool)
            for i in range(len(indices)):
                rx[i], rm[i] = antialias_resample_1d(mat[i], msk[i], target_len)
            out_x[ch] = rx
            out_m[ch] = rm
    return out_x, out_m


@dataclass
class HydraulicTensorBatch:
    signals: dict[str, torch.Tensor]  # ch -> (B, L_ch)
    masks: dict[str, torch.Tensor]  # ch -> (B, L_ch) bool
    stacked_signal: torch.Tensor | None  # (B, C, L) when uniform target_len is used
    stacked_mask: torch.Tensor | None  # (B, C, L) bool
    targets: dict[str, torch.Tensor]  # comp -> (B,) long (-100 = unavailable)
    sample_ids: list[str]
    group_ids: list[str]


class MultirateCycleDataset(Dataset[dict[str, object]]):
    """Dataset keeping per-channel native rates and explicit validity masks."""

    def __init__(
        self,
        channel_order: tuple[str, ...],
        signals: dict[str, np.ndarray],
        masks: dict[str, np.ndarray],
        targets: dict[str, np.ndarray],
        sample_ids: list[str],
        group_ids: list[str],
        uniform_length: bool = False,
    ) -> None:
        self.channel_order = channel_order
        self.signals = signals
        self.masks = masks
        self.targets = targets
        self.sample_ids = sample_ids
        self.group_ids = group_ids
        self.uniform_length = uniform_length
        self._n = len(sample_ids)

    def __len__(self) -> int:
        return self._n

    def __getitem__(self, idx: int) -> dict[str, object]:
        return {
            "signals": {ch: torch.from_numpy(self.signals[ch][idx]) for ch in self.channel_order},
            "masks": {ch: torch.from_numpy(self.masks[ch][idx]) for ch in self.channel_order},
            "targets": {c: torch.tensor(int(arr[idx]), dtype=torch.long) for c, arr in self.targets.items()},
            "sample_id": self.sample_ids[idx],
            "group_id": self.group_ids[idx],
        }


def make_collate_fn(channel_order: tuple[str, ...], uniform_length: bool = False):
    def collate(items: list[dict[str, object]]) -> HydraulicTensorBatch:
        sig_out: dict[str, torch.Tensor] = {}
        msk_out: dict[str, torch.Tensor] = {}
        for ch in channel_order:
            sig_out[ch] = torch.stack([it["signals"][ch] for it in items], dim=0)  # type: ignore[index]
            msk_out[ch] = torch.stack([it["masks"][ch] for it in items], dim=0)  # type: ignore[index]
        stacked_s = torch.stack([sig_out[ch] for ch in channel_order], dim=1) if uniform_length else None
        stacked_m = torch.stack([msk_out[ch] for ch in channel_order], dim=1) if uniform_length else None
        first_targets = items[0]["targets"]
        assert isinstance(first_targets, dict)
        tgt_keys = list(first_targets.keys())
        tgt_out = {c: torch.stack([it["targets"][c] for it in items], dim=0) for c in tgt_keys}  # type: ignore[index]
        return HydraulicTensorBatch(
            signals=sig_out,
            masks=msk_out,
            stacked_signal=stacked_s,
            stacked_mask=stacked_m,
            targets=tgt_out,
            sample_ids=[str(it["sample_id"]) for it in items],
            group_ids=[str(it["group_id"]) for it in items],
        )

    return collate


def make_deterministic_loader(
    dataset: MultirateCycleDataset,
    *,
    batch_size: int = 32,
    shuffle: bool = False,
    seed: int = 42,
) -> DataLoader[dict[str, object]]:
    gen = torch.Generator()
    gen.manual_seed(seed)
    return DataLoader(
        dataset,
        batch_size=batch_size,
        shuffle=shuffle,
        generator=gen if shuffle else None,
        num_workers=0,
        collate_fn=make_collate_fn(dataset.channel_order, uniform_length=dataset.uniform_length),
    )
