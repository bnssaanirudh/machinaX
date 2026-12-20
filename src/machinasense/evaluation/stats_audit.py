"""Block/group-level paired bootstrap CIs, Holm-Bonferroni, and group coverage audit (C54, C72, C95)."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

import numpy as np


def paired_group_bootstrap_ci(
    scores_a: np.ndarray,
    scores_b: np.ndarray,
    group_ids: list[str],
    *,
    n_boot: int = 1000,
    alpha: float = 0.05,
    seed: int = 42,
) -> dict[str, Any]:
    """Paired bootstrap CI on mean(scores_a - scores_b) resampling ENTIRE groups/blocks.

    Avoids overly narrow sample-wise CIs when adjacent cycles are strongly correlated.
    Explicitly reports the independent group count ``n_groups``.
    """
    a = np.asarray(scores_a, dtype=np.float64)
    b = np.asarray(scores_b, dtype=np.float64)
    if a.shape != b.shape or len(a) != len(group_ids):
        raise ValueError("scores_a, scores_b, and group_ids must have identical length")
    diff = a - b
    grp_to_idx: dict[str, list[int]] = defaultdict(list)
    for i, gid in enumerate(group_ids):
        grp_to_idx[str(gid)].append(i)
    groups = sorted(grp_to_idx.keys())
    n_g = len(groups)
    obs_diff = float(np.mean(diff))
    if n_g < 2:
        return {
            "n_samples": len(diff),
            "n_groups": n_g,
            "mean_diff_a_minus_b": obs_diff,
            "ci_low": None,
            "ci_high": None,
            "note": "Insufficient independent groups (<2) for defensible group bootstrap.",
        }

    grp_means = np.array([np.mean(diff[grp_to_idx[g]]) for g in groups], dtype=np.float64)
    grp_weights = np.array([len(grp_to_idx[g]) for g in groups], dtype=np.float64)

    rng = np.random.default_rng(seed)
    boot_vals = np.empty(n_boot, dtype=np.float64)
    for bi in range(n_boot):
        pick = rng.integers(0, n_g, size=n_g)
        w = grp_weights[pick]
        boot_vals[bi] = float(np.sum(grp_means[pick] * w) / np.sum(w))

    lo = float(np.quantile(boot_vals, alpha / 2.0))
    hi = float(np.quantile(boot_vals, 1.0 - alpha / 2.0))
    # Two-sided sign-flip / bootstrap tail proportion against 0
    p_ge = float(np.mean(boot_vals >= 0.0))
    p_le = float(np.mean(boot_vals <= 0.0))
    p_two = float(min(1.0, 2.0 * min(p_ge, p_le)))

    return {
        "n_samples": int(len(diff)),
        "n_groups": n_g,
        "n_boot": n_boot,
        "alpha": alpha,
        "mean_diff_a_minus_b": obs_diff,
        "ci_low": lo,
        "ci_high": hi,
        "bootstrap_p_two_sided": p_two,
        "overlaps_zero": bool(lo <= 0.0 <= hi),
        "caveat": (
            f"Resampled across {n_g} block groups; limited independent group count widens uncertainty "
            "and does not guarantee cross-rig or field-fleet generalization."
        ),
    }


def holm_bonferroni_adjust(p_values: dict[str, float]) -> dict[str, float]:
    """Holm-Bonferroni step-down adjusted p-values for multiple-comparison control."""
    m = len(p_values)
    if m == 0:
        return {}
    ordered = sorted(p_values.items(), key=lambda kv: kv[1])
    adjusted: dict[str, float] = {}
    running_max = 0.0
    for rank, (k, p) in enumerate(ordered):
        val = min(1.0, float(p) * (m - rank))
        running_max = max(running_max, val)
        adjusted[k] = running_max
    return adjusted


def group_coverage_qualification(
    covered_flags: np.ndarray,
    group_ids: list[str],
    *,
    min_group_support: int = 10,
) -> dict[str, Any]:
    """Evaluate empirical marginal vs per-group coverage & worst sufficiently supported group (C72)."""
    cov = np.asarray(covered_flags, dtype=np.float64)
    grp_map: dict[str, list[float]] = defaultdict(list)
    for val, gid in zip(cov, group_ids, strict=True):
        grp_map[str(gid)].append(float(val))
    per_group: dict[str, dict[str, Any]] = {}
    supported_covs: list[tuple[str, float]] = []
    for gid, vals in sorted(grp_map.items()):
        c_g = float(np.mean(vals))
        n_g = len(vals)
        per_group[gid] = {"n": n_g, "coverage": c_g, "sufficient_support": n_g >= min_group_support}
        if n_g >= min_group_support:
            supported_covs.append((gid, c_g))
    worst = min(supported_covs, key=lambda kv: kv[1]) if supported_covs else None
    return {
        "n_samples": int(len(cov)),
        "n_groups": len(per_group),
        "marginal_sample_coverage": float(np.mean(cov)) if len(cov) else None,
        "min_group_support_threshold": min_group_support,
        "n_sufficiently_supported_groups": len(supported_covs),
        "worst_supported_group": {"group_id": worst[0], "coverage": worst[1]} if worst else None,
        "per_group": per_group,
        "caveat": (
            "Split conformal guarantees marginal coverage only under exchangeability; "
            "it does NOT guarantee conditional per-group or shifted-data coverage."
        ),
    }
