"""Digest-keyed local cache for parsed UCI Hydraulic Systems arrays (speed helper, gitignored)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from machinasense.data.hydraulic_parser import ParsedHydraulicDataset, parse_hydraulic_dataset
from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER
from machinasense.schemas import DatasetManifest


def load_hydraulic_cached(
    data_dir: Path,
    *,
    block_size: int = 20,
    cache_path: Path | None = None,
) -> ParsedHydraulicDataset:
    """Load parsed hydraulic dataset using a manifest-digest-verified local cache if present."""
    manifest_path = data_dir / "dataset_manifest.json"
    if not manifest_path.is_file():
        manifest_path = data_dir.parent / "dataset_manifest.json"
    manifest = DatasetManifest.model_validate_json_file(manifest_path)
    digest = manifest.digest()

    if cache_path is None:
        cache_path = manifest_path.parent / "parsed_cache.npz"
    meta_path = cache_path.with_suffix(".meta.json")

    if cache_path.is_file() and meta_path.is_file():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if meta.get("manifest_digest") == digest:
            npz = np.load(cache_path, allow_pickle=False)
            n = int(meta["n_samples"])
            sample_ids = list(meta["sample_ids"])
            effective_block = max(1, block_size)
            group_ids = [f"block_{i // effective_block:03d}" for i in range(n)]
            targets = pd.DataFrame(meta["targets_columns"], index=sample_ids)
            targets.index.name = "sample_id"
            targets["cycle_index"] = np.arange(n, dtype=int)
            targets["group_id"] = group_ids
            channel_arrays = {ch: npz[f"x_{ch}"] for ch in HYDRAULIC_CHANNEL_ORDER}
            channel_masks = {ch: npz[f"m_{ch}"].astype(bool) for ch in HYDRAULIC_CHANNEL_ORDER}
            return ParsedHydraulicDataset(
                manifest=manifest,
                sample_ids=sample_ids,
                group_ids=group_ids,
                channel_arrays=channel_arrays,
                channel_masks=channel_masks,
                sampling_rates={ch: float(manifest.data_schema[ch].sampling_rate_hz) for ch in HYDRAULIC_CHANNEL_ORDER},
                units={ch: manifest.data_schema[ch].unit for ch in HYDRAULIC_CHANNEL_ORDER},
                targets=targets,
            )

    parsed = parse_hydraulic_dataset(data_dir, manifest=manifest, verify_hashes=True, block_size=block_size)
    arrays_to_save = {}
    for ch in HYDRAULIC_CHANNEL_ORDER:
        arrays_to_save[f"x_{ch}"] = parsed.channel_arrays[ch]
        arrays_to_save[f"m_{ch}"] = parsed.channel_masks[ch]
    np.savez(cache_path, **arrays_to_save)  # type: ignore[arg-type]
    meta_cols = {
        c: parsed.targets[c].tolist()
        for c in parsed.targets.columns
        if c not in {"cycle_index", "group_id"}
    }
    meta_path.write_text(
        json.dumps(
            {
                "manifest_digest": digest,
                "n_samples": len(parsed.sample_ids),
                "sample_ids": parsed.sample_ids,
                "targets_columns": meta_cols,
            }
        ),
        encoding="utf-8",
    )
    return parsed
