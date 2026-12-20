"""Strict native-rate parser for UCI Hydraulic Systems cycles and targets (C04)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from machinasense.data.hydraulic_spec import (
    HYDRAULIC_CHANNEL_ORDER,
    HYDRAULIC_CLASS_MAP,
    HYDRAULIC_CYCLE_SECONDS,
    HYDRAULIC_PROFILE_COLUMNS,
)
from machinasense.hashing import sha256_file
from machinasense.schemas import DatasetManifest, SensorCycle


class HydraulicParseError(ValueError):
    """Raised when hydraulic data files violate expected schema, alignment, or value contracts."""


@dataclass
class ParsedHydraulicDataset:
    """In-memory representation separating input-only arrays from target table."""

    manifest: DatasetManifest
    sample_ids: list[str]
    group_ids: list[str]
    channel_arrays: dict[str, np.ndarray]  # ch -> float32 (N, L_ch)
    channel_masks: dict[str, np.ndarray]  # ch -> bool (N, L_ch), True=valid
    sampling_rates: dict[str, float]
    units: dict[str, str]
    targets: pd.DataFrame  # indexed by sample_id, includes stable_flag metadata separately

    def to_sensor_cycles(self, indices: list[int] | None = None) -> list[SensorCycle]:
        """Convert selected rows into validated input-only SensorCycle objects (no labels)."""
        idxs = list(range(len(self.sample_ids))) if indices is None else indices
        out: list[SensorCycle] = []
        for idx in idxs:
            sid = self.sample_ids[idx]
            gid = self.group_ids[idx]
            channels = {
                ch: [float(v) for v in np.where(self.channel_masks[ch][idx], self.channel_arrays[ch][idx], 0.0)]
                for ch in HYDRAULIC_CHANNEL_ORDER
            }
            masks = {
                ch: [bool(m) for m in self.channel_masks[ch][idx]]
                for ch in HYDRAULIC_CHANNEL_ORDER
            }
            out.append(
                SensorCycle(
                    sample_id=sid,
                    dataset_id=self.manifest.source_id,
                    group_id=gid,
                    observed_until=float((idx + 1) * HYDRAULIC_CYCLE_SECONDS),
                    channels=channels,
                    sampling_rates=dict(self.sampling_rates),
                    masks=masks,
                    units=dict(self.units),
                    quality_flags={"contains_missing": any(not all(masks[ch]) for ch in masks)},
                )
            )
        return out


def _read_numeric_matrix(path: Path, expected_cols: int, ch_name: str) -> np.ndarray:
    if not path.is_file():
        raise HydraulicParseError(f"Missing sensor file for '{ch_name}': {path}")
    try:
        arr = np.loadtxt(path, dtype=np.float64)
    except Exception as exc:
        raise HydraulicParseError(f"Failed to parse numeric file '{path}': {exc}") from exc
    if arr.ndim == 1:
        arr = arr.reshape(1, -1)
    if arr.ndim != 2:
        raise HydraulicParseError(f"Channel '{ch_name}' expected 2D array, got shape {arr.shape}")
    if arr.shape[1] != expected_cols:
        raise HydraulicParseError(
            f"Channel '{ch_name}' length mismatch: got {arr.shape[1]}, expected {expected_cols}"
        )
    return arr


def parse_hydraulic_dataset(
    data_dir: Path,
    manifest: DatasetManifest | None = None,
    *,
    verify_hashes: bool = True,
    block_size: int = 10,
) -> ParsedHydraulicDataset:
    """Parse native-rate hydraulic sensor files and profile targets with strict checks."""
    if manifest is None:
        manifest_path = data_dir / "dataset_manifest.json"
        if not manifest_path.is_file():
            manifest_path = data_dir.parent / "dataset_manifest.json"
        if not manifest_path.is_file():
            raise HydraulicParseError(f"dataset_manifest.json not found for {data_dir}")
        manifest = DatasetManifest.model_validate_json_file(manifest_path)

    if verify_hashes:
        for fname, expected_hash in manifest.file_hashes.items():
            if fname.endswith(".zip"):
                continue
            fpath = data_dir / fname
            if not fpath.is_file():
                raise HydraulicParseError(f"Manifest file missing: {fpath}")
            actual = sha256_file(fpath)
            if actual != expected_hash:
                raise HydraulicParseError(
                    f"SHA-256 mismatch for '{fname}': got {actual}, manifest has {expected_hash}"
                )

    profile_path = data_dir / "profile.txt"
    if not profile_path.is_file():
        raise HydraulicParseError(f"Missing target file: {profile_path}")
    try:
        profile = np.loadtxt(profile_path, dtype=np.float64)
    except Exception as exc:
        raise HydraulicParseError(f"Failed to parse profile.txt: {exc}") from exc
    if profile.ndim == 1:
        profile = profile.reshape(1, -1)
    if profile.shape[1] != len(HYDRAULIC_PROFILE_COLUMNS):
        raise HydraulicParseError(
            f"profile.txt expected {len(HYDRAULIC_PROFILE_COLUMNS)} columns, got {profile.shape[1]}"
        )
    if not np.all(np.isfinite(profile)):
        raise HydraulicParseError("profile.txt contains NaN or Inf values")

    n_cycles = profile.shape[0]
    if manifest.n_samples and n_cycles != manifest.n_samples:
        raise HydraulicParseError(
            f"Cycle count mismatch: profile.txt has {n_cycles}, manifest says {manifest.n_samples}"
        )

    targets_data: dict[str, list[str] | list[int]] = {}
    for col_idx, col_name in enumerate(HYDRAULIC_PROFILE_COLUMNS):
        vals = profile[:, col_idx]
        if not np.allclose(vals, np.round(vals)):
            raise HydraulicParseError(f"Target column '{col_name}' contains non-integer values")
        int_vals = np.round(vals).astype(int)
        if col_name in HYDRAULIC_CLASS_MAP:
            allowed = set(HYDRAULIC_CLASS_MAP[col_name])
            str_vals = [str(v) for v in int_vals]
            unknown = set(str_vals) - allowed
            if unknown:
                raise HydraulicParseError(
                    f"Illegal label values in '{col_name}': {sorted(unknown)}; allowed={sorted(allowed)}"
                )
            targets_data[col_name] = str_vals
        else:
            # stable_flag: expected {0, 1}
            if not set(int_vals.tolist()).issubset({0, 1}):
                raise HydraulicParseError(
                    f"Unexpected values in '{col_name}': {sorted(set(int_vals.tolist()))}"
                )
            targets_data[col_name] = int_vals.tolist()

    sample_ids = [f"{manifest.source_id}_c{i:04d}" for i in range(n_cycles)]
    effective_block = max(1, block_size)
    group_ids = [f"block_{i // effective_block:03d}" for i in range(n_cycles)]

    targets = pd.DataFrame(targets_data, index=sample_ids)
    targets.index.name = "sample_id"
    targets["cycle_index"] = np.arange(n_cycles, dtype=int)
    targets["group_id"] = group_ids

    channel_arrays: dict[str, np.ndarray] = {}
    channel_masks: dict[str, np.ndarray] = {}
    sampling_rates: dict[str, float] = {}
    units: dict[str, str] = {}

    for ch in HYDRAULIC_CHANNEL_ORDER:
        if ch not in manifest.data_schema:
            raise HydraulicParseError(f"Channel '{ch}' missing from manifest schema")
        spec = manifest.data_schema[ch]
        raw_mat = _read_numeric_matrix(data_dir / f"{ch}.txt", spec.expected_length, ch)
        if raw_mat.shape[0] != n_cycles:
            raise HydraulicParseError(
                f"Cycle alignment mismatch on '{ch}': got {raw_mat.shape[0]}, profile has {n_cycles}"
            )
        mask = np.isfinite(raw_mat)
        clean = np.where(mask, raw_mat, np.nan).astype(np.float32)
        channel_arrays[ch] = clean
        channel_masks[ch] = mask
        sampling_rates[ch] = float(spec.sampling_rate_hz)
        units[ch] = spec.unit

    return ParsedHydraulicDataset(
        manifest=manifest,
        sample_ids=sample_ids,
        group_ids=group_ids,
        channel_arrays=channel_arrays,
        channel_masks=channel_masks,
        sampling_rates=sampling_rates,
        units=units,
        targets=targets,
    )
