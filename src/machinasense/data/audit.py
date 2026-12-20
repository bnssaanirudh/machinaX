"""Exploratory audit for hydraulic cycles: distributions, correlations, duplicates, stability (C05)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from machinasense.data.hydraulic_parser import ParsedHydraulicDataset
from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_COMPONENTS
from machinasense.hashing import sha256_bytes


def run_hydraulic_audit(dataset: ParsedHydraulicDataset) -> dict[str, Any]:
    """Produce a comprehensive, leakage-safe exploratory audit dictionary."""
    n_cycles = len(dataset.sample_ids)
    channel_stats: dict[str, dict[str, Any]] = {}
    cycle_hashes: dict[str, list[str]] = {}
    cycle_means = np.zeros((n_cycles, len(HYDRAULIC_CHANNEL_ORDER)), dtype=np.float64)

    for c_idx, ch in enumerate(HYDRAULIC_CHANNEL_ORDER):
        arr = dataset.channel_arrays[ch].astype(np.float64)
        mask = dataset.channel_masks[ch]
        valid = arr[mask]
        missing_count = int((~mask).sum())
        total_count = int(mask.size)
        per_cycle_mean = np.array(
            [float(arr[i][mask[i]].mean()) if mask[i].any() else np.nan for i in range(n_cycles)]
        )
        cycle_means[:, c_idx] = np.nan_to_num(per_cycle_mean, nan=0.0)

        # Lag-1 autocorrelation of cycle means measures sequential correlation across adjacent cycles
        valid_pairs = np.isfinite(per_cycle_mean[:-1]) & np.isfinite(per_cycle_mean[1:])
        lag1_corr = None
        if n_cycles > 2 and valid_pairs.sum() >= 3:
            a = per_cycle_mean[:-1][valid_pairs]
            b = per_cycle_mean[1:][valid_pairs]
            if a.std() > 1e-12 and b.std() > 1e-12:
                lag1_corr = float(np.corrcoef(a, b)[0, 1])

        channel_stats[ch] = {
            "sampling_rate_hz": dataset.sampling_rates[ch],
            "unit": dataset.units[ch],
            "length_per_cycle": int(arr.shape[1]),
            "missing_values": missing_count,
            "missing_fraction": float(missing_count / total_count) if total_count else 0.0,
            "min": float(np.min(valid)) if valid.size else None,
            "max": float(np.max(valid)) if valid.size else None,
            "mean": float(np.mean(valid)) if valid.size else None,
            "std": float(np.std(valid)) if valid.size else None,
            "q05": float(np.quantile(valid, 0.05)) if valid.size else None,
            "q50": float(np.quantile(valid, 0.50)) if valid.size else None,
            "q95": float(np.quantile(valid, 0.95)) if valid.size else None,
            "lag1_cycle_mean_autocorr": lag1_corr,
        }

    # Exact duplicate cycle detection across all channels
    for i, sid in enumerate(dataset.sample_ids):
        digest_input = b"".join(
            dataset.channel_arrays[ch][i].tobytes() + dataset.channel_masks[ch][i].tobytes()
            for ch in HYDRAULIC_CHANNEL_ORDER
        )
        h = sha256_bytes(digest_input)
        cycle_hashes.setdefault(h, []).append(sid)
    exact_duplicates = [sids for sids in cycle_hashes.values() if len(sids) > 1]

    # Near-duplicate / adjacent distance audit on standardized cycle means
    col_std = cycle_means.std(axis=0)
    col_std = np.where(col_std < 1e-12, 1.0, col_std)
    z = (cycle_means - cycle_means.mean(axis=0)) / col_std
    adj_dists = np.linalg.norm(np.diff(z, axis=0), axis=1) if n_cycles > 1 else np.array([])
    near_dup_adjacent = int(np.sum(adj_dists < 0.05)) if adj_dists.size else 0

    # Cross-channel correlation summary (top absolute pairs)
    corr_pairs: list[dict[str, Any]] = []
    if n_cycles > 2:
        std_mask = cycle_means.std(axis=0) > 1e-12
        if std_mask.sum() >= 2:
            corr_mat = np.atleast_2d(np.corrcoef(cycle_means.T))
            for i in range(len(HYDRAULIC_CHANNEL_ORDER)):
                for j in range(i + 1, len(HYDRAULIC_CHANNEL_ORDER)):
                    val = corr_mat[i, j]
                    if np.isfinite(val):
                        corr_pairs.append(
                            {
                                "ch_a": HYDRAULIC_CHANNEL_ORDER[i],
                                "ch_b": HYDRAULIC_CHANNEL_ORDER[j],
                                "pearson_r": float(val),
                            }
                        )
            corr_pairs.sort(key=lambda d: abs(d["pearson_r"]), reverse=True)

    # Class / severity counts and stability cross-tabs
    class_counts: dict[str, dict[str, int]] = {}
    stability_crosstab: dict[str, dict[str, dict[str, int]]] = {}
    label_run_counts: dict[str, int] = {}
    for comp in HYDRAULIC_COMPONENTS:
        vc = dataset.targets[comp].value_counts().sort_index()
        class_counts[comp] = {str(k): int(v) for k, v in vc.items()}
        vals = dataset.targets[comp].tolist()
        runs = 1 if vals else 0
        for a, b in zip(vals, vals[1:], strict=False):
            if a != b:
                runs += 1
        label_run_counts[comp] = runs

        ct: dict[str, dict[str, int]] = {}
        for cls_val, grp in dataset.targets.groupby(comp):
            s_vc = grp["stable_flag"].value_counts().sort_index()
            ct[str(cls_val)] = {str(int(float(str(k)))): int(v) for k, v in s_vc.items()}
        stability_crosstab[comp] = ct

    stable_vc = dataset.targets["stable_flag"].value_counts().sort_index()
    stable_counts = {str(int(float(str(k)))): int(v) for k, v in stable_vc.items()}

    # Joint operating state count (unique combination of 4 component labels)
    joint_states = (
        dataset.targets[list(HYDRAULIC_COMPONENTS)]
        .astype(str)
        .agg("|".join, axis=1)
        .value_counts()
    )

    return {
        "dataset_id": dataset.manifest.source_id,
        "acquisition_type": dataset.manifest.acquisition_type.value,
        "manifest_digest": dataset.manifest.digest(),
        "n_cycles": n_cycles,
        "n_channels": len(HYDRAULIC_CHANNEL_ORDER),
        "channel_stats": channel_stats,
        "exact_duplicate_groups": exact_duplicates,
        "n_exact_duplicate_groups": len(exact_duplicates),
        "adjacent_standardized_l2_median": float(np.median(adj_dists)) if adj_dists.size else None,
        "near_duplicate_adjacent_pairs_lt_0_05": near_dup_adjacent,
        "top_channel_correlations": corr_pairs[:15],
        "class_counts": class_counts,
        "label_contiguous_run_counts": label_run_counts,
        "stable_flag_counts": stable_counts,
        "stability_crosstab_by_component": stability_crosstab,
        "n_unique_joint_states": int(len(joint_states)),
        "limitations": list(dataset.manifest.limitations),
    }


def write_audit_report(audit: dict[str, Any], json_path: Path, md_path: Path | None = None) -> None:
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(audit, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if md_path is not None:
        md_path.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            f"# Exploratory Data Audit: `{audit['dataset_id']}`",
            "",
            f"- **Acquisition type:** `{audit['acquisition_type']}`",
            f"- **Cycles:** {audit['n_cycles']} | **Channels:** {audit['n_channels']}",
            f"- **Manifest digest:** `{audit['manifest_digest']}`",
            f"- **Exact duplicate groups:** {audit['n_exact_duplicate_groups']}",
            f"- **Unique joint component states:** {audit['n_unique_joint_states']}",
            f"- **stable_flag counts (target-side metadata only):** `{audit['stable_flag_counts']}`",
            "",
            "## Class / Severity Counts & Contiguous Run Counts",
            "",
            "| Component | Counts | Contiguous Label Runs |",
            "|---|---|---:|",
        ]
        for comp, counts in audit["class_counts"].items():
            lines.append(f"| `{comp}` | `{counts}` | {audit['label_contiguous_run_counts'][comp]} |")
        lines.extend(
            [
                "",
                "## Channel Summary & Lag-1 Sequential Autocorrelation",
                "",
                "| Channel | Rate (Hz) | Len | Unit | Missing % | Mean | Std | Lag-1 r |",
                "|---|---:|---:|---|---:|---:|---:|---:|",
            ]
        )
        for ch, s in audit["channel_stats"].items():
            lag1 = f"{s['lag1_cycle_mean_autocorr']:.3f}" if s["lag1_cycle_mean_autocorr"] is not None else "n/a"
            mean_s = f"{s['mean']:.3f}" if s["mean"] is not None else "n/a"
            std_s = f"{s['std']:.3f}" if s["std"] is not None else "n/a"
            lines.append(
                f"| `{ch}` | {s['sampling_rate_hz']} | {s['length_per_cycle']} | {s['unit']} | "
                f"{100.0 * s['missing_fraction']:.2f}% | {mean_s} | {std_s} | {lag1} |"
            )
        lines.extend(["", "## Limitations", ""])
        for lim in audit["limitations"]:
            lines.append(f"- {lim}")
        lines.append("")
        md_path.write_text("\n".join(lines), encoding="utf-8")
