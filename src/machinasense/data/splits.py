"""Deterministic blocked and group-level split registry with guard gaps (C06)."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from machinasense.schemas import SplitManifest

SPLIT_NAMES = ("train", "validation", "calibration", "test")


def _allocate_blocks_stratified(
    block_ids: list[str],
    block_labels: dict[str, tuple[str, ...]],
    ratios: dict[str, float],
    seed: int,
) -> dict[str, list[str]]:
    """Assign whole blocks to splits trying to maximize multi-component class coverage.

    Uses greedy coverage + deficit scoring with deterministic seeded tie-breaking.
    Never splits an individual block across multiple splits.
    """
    total_ratio = sum(ratios.values())
    if abs(total_ratio - 1.0) > 1e-6:
        raise ValueError(f"Split ratios must sum to 1.0, got {total_ratio}")
    if len(block_ids) < len(SPLIT_NAMES):
        raise ValueError(
            f"Need at least {len(SPLIT_NAMES)} distinct blocks/groups, got {len(block_ids)}"
        )

    rng = np.random.default_rng(seed)
    shuffled = list(block_ids)
    rng.shuffle(shuffled)

    # First ensure every split gets at least 1 block
    targets = {s: max(1.0, ratios[s] * len(block_ids)) for s in SPLIT_NAMES}
    assigned: dict[str, list[str]] = {s: [] for s in SPLIT_NAMES}
    seen_labels: dict[str, list[Counter[str]]] = {}
    n_heads = len(next(iter(block_labels.values()))) if block_labels else 0
    for s in SPLIT_NAMES:
        seen_labels[s] = [Counter() for _ in range(n_heads)]

    # Order blocks by rarity of their label tuple (rarest assigned early so all splits get coverage)
    tuple_counts = Counter(block_labels[b] for b in shuffled)
    ordered = sorted(shuffled, key=lambda b: (tuple_counts[block_labels[b]], shuffled.index(b)))

    for bid in ordered:
        lbl_tuple = block_labels[bid]
        best_split = None
        best_score = None
        for s in SPLIT_NAMES:
            # Prefer splits that have not yet seen these component labels, while respecting ratio budget
            remaining_capacity = targets[s] - len(assigned[s])
            novelty = sum(
                1.0 / (1.0 + seen_labels[s][h][lbl_tuple[h]])
                for h in range(n_heads)
            )
            empty_bonus = 100.0 if len(assigned[s]) == 0 else 0.0
            # Soft penalty once over budget
            budget_term = remaining_capacity * 1.5
            score = empty_bonus + novelty * 2.0 + budget_term
            if best_score is None or score > best_score:
                best_score = score
                best_split = s
        assert best_split is not None
        assigned[best_split].append(bid)
        for h in range(n_heads):
            seen_labels[best_split][h][lbl_tuple[h]] += 1

    return {s: sorted(v) for s, v in assigned.items()}


def make_blocked_split(
    dataset_id: str,
    dataset_manifest_hash: str,
    sample_ids: list[str],
    targets: pd.DataFrame,
    label_columns: list[str],
    *,
    block_size: int = 20,
    guard_gap: int = 2,
    ratios: dict[str, float] | None = None,
    seed: int = 42,
    limitations: list[str] | None = None,
) -> SplitManifest:
    """Create a deterministic contiguous-block split with conservative boundary guard gaps.

    Boundary ``guard_gap`` cycles on each end of every block adjacent to a different split
    are dropped so temporally neighboring cycles never sit in two different splits.
    """
    if ratios is None:
        ratios = {"train": 0.55, "validation": 0.15, "calibration": 0.15, "test": 0.15}
    if block_size < 2:
        raise ValueError("block_size must be >= 2")
    if guard_gap < 0:
        raise ValueError("guard_gap must be >= 0")

    n = len(sample_ids)
    blocks: dict[str, list[int]] = {}
    for idx in range(n):
        bid = f"blk_{idx // block_size:04d}"
        blocks.setdefault(bid, []).append(idx)

    # Represent each block by its mode label per component for balanced block allocation
    block_labels: dict[str, tuple[str, ...]] = {}
    for bid, idxs in blocks.items():
        sids = [sample_ids[i] for i in idxs]
        modes = tuple(str(targets.loc[sids, col].mode().iloc[0]) for col in label_columns)
        block_labels[bid] = modes

    block_assignment = _allocate_blocks_stratified(sorted(blocks.keys()), block_labels, ratios, seed)
    block_to_split = {bid: s for s, bids in block_assignment.items() for bid in bids}

    # Build raw split index assignment per position
    idx_split: list[str] = [block_to_split[f"blk_{i // block_size:04d}"] for i in range(n)]

    # Drop guard_gap boundary cycles whenever a block borders a DIFFERENT split
    keep = np.ones(n, dtype=bool)
    if guard_gap > 0:
        for i in range(n):
            my_split = idx_split[i]
            # Check left and right within guard_gap window
            lo = max(0, i - guard_gap)
            hi = min(n, i + guard_gap + 1)
            for j in range(lo, hi):
                if idx_split[j] != my_split:
                    keep[i] = False
                    break

    split_ids: dict[str, list[str]] = {s: [] for s in SPLIT_NAMES}
    group_assignments: dict[str, str] = {}
    for i in range(n):
        if not keep[i]:
            continue
        sid = sample_ids[i]
        bid = f"blk_{i // block_size:04d}"
        split_ids[idx_split[i]].append(sid)
        group_assignments[sid] = bid

    for s in SPLIT_NAMES:
        if not split_ids[s]:
            raise ValueError(
                f"Split '{s}' became empty after guard_gap={guard_gap}. "
                "Increase block_size or decrease guard_gap."
            )

    dropped_count = int((~keep).sum())
    default_lims = [
        f"Contiguous temporal block split (block_size={block_size}, guard_gap={guard_gap}, "
        f"dropped_guard_cycles={dropped_count}).",
        "Does not prove independent physical rig-run generalization because source lacks run IDs.",
    ]
    manifest = SplitManifest(
        dataset_id=dataset_id,
        dataset_manifest_hash=dataset_manifest_hash,
        group_policy=f"contiguous_block_guard_gap_b{block_size}_g{guard_gap}",
        guard_gap=guard_gap,
        seed=seed,
        train_ids=split_ids["train"],
        validation_ids=split_ids["validation"],
        calibration_ids=split_ids["calibration"],
        test_ids=split_ids["test"],
        group_assignments=group_assignments,
        limitations=(limitations or []) + default_lims,
    ).with_computed_sha256()

    assert_no_split_leakage(manifest, sample_order=sample_ids)
    return manifest


def make_group_split(
    dataset_id: str,
    dataset_manifest_hash: str,
    sample_ids: list[str],
    group_ids: list[str],
    *,
    ratios: dict[str, float] | None = None,
    seed: int = 42,
    group_policy: str = "explicit_group_id",
    limitations: list[str] | None = None,
) -> SplitManifest:
    """Split strictly by explicit physical group/engine/unit ID (zero overlap)."""
    if ratios is None:
        ratios = {"train": 0.55, "validation": 0.15, "calibration": 0.15, "test": 0.15}
    if len(sample_ids) != len(group_ids):
        raise ValueError("sample_ids and group_ids length mismatch")

    unique_groups = sorted(set(group_ids))
    if len(unique_groups) < len(SPLIT_NAMES):
        raise ValueError(
            f"Need at least {len(SPLIT_NAMES)} distinct groups, got {len(unique_groups)}"
        )

    rng = np.random.default_rng(seed)
    shuffled = list(unique_groups)
    rng.shuffle(shuffled)

    counts = {s: max(1, int(round(ratios[s] * len(shuffled)))) for s in SPLIT_NAMES}
    # Rebalance to match exact number of groups
    while sum(counts.values()) > len(shuffled):
        largest = max(SPLIT_NAMES, key=lambda s: counts[s])
        if counts[largest] > 1:
            counts[largest] -= 1
    while sum(counts.values()) < len(shuffled):
        counts["train"] += 1

    group_to_split: dict[str, str] = {}
    cursor = 0
    for s in SPLIT_NAMES:
        for gid in shuffled[cursor : cursor + counts[s]]:
            group_to_split[gid] = s
        cursor += counts[s]

    split_ids: dict[str, list[str]] = {s: [] for s in SPLIT_NAMES}
    group_assignments: dict[str, str] = {}
    for sid, gid in zip(sample_ids, group_ids, strict=True):
        split_ids[group_to_split[gid]].append(sid)
        group_assignments[sid] = gid

    manifest = SplitManifest(
        dataset_id=dataset_id,
        dataset_manifest_hash=dataset_manifest_hash,
        group_policy=group_policy,
        guard_gap=0,
        seed=seed,
        train_ids=split_ids["train"],
        validation_ids=split_ids["validation"],
        calibration_ids=split_ids["calibration"],
        test_ids=split_ids["test"],
        group_assignments=group_assignments,
        limitations=limitations or [],
    ).with_computed_sha256()

    assert_no_split_leakage(manifest)
    return manifest


def assert_no_split_leakage(
    manifest: SplitManifest,
    *,
    sample_order: list[str] | None = None,
    raw_digests: dict[str, str] | None = None,
) -> None:
    """Explicitly assert ID, group, temporal guard-gap, and raw-recording disjointness."""
    splits = {
        "train": set(manifest.train_ids),
        "validation": set(manifest.validation_ids),
        "calibration": set(manifest.calibration_ids),
        "test": set(manifest.test_ids),
    }
    names = list(splits.keys())
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            overlap = splits[names[i]] & splits[names[j]]
            if overlap:
                raise AssertionError(
                    f"Split ID leakage between {names[i]} and {names[j]}: {sorted(overlap)[:5]}"
                )

    if manifest.group_assignments:
        seen_groups: dict[str, str] = {}
        for s_name, s_ids in splits.items():
            for sid in s_ids:
                gid = manifest.group_assignments[sid]
                if gid in seen_groups and seen_groups[gid] != s_name:
                    raise AssertionError(
                        f"Group leakage: group {gid} in {seen_groups[gid]} and {s_name}"
                    )
                seen_groups[gid] = s_name

    if sample_order is not None and manifest.guard_gap > 0:
        pos = {sid: idx for idx, sid in enumerate(sample_order)}
        sid_to_split = {sid: s for s, ids in splits.items() for sid in ids}
        assigned_positions = sorted((pos[sid], sid_to_split[sid]) for sid in sid_to_split if sid in pos)
        for (p1, s1), (p2, s2) in zip(assigned_positions, assigned_positions[1:], strict=False):
            if s1 != s2 and (p2 - p1) <= manifest.guard_gap:
                raise AssertionError(
                    f"Guard gap violation: {s1}@{p1} and {s2}@{p2} separated by {p2 - p1} <= {manifest.guard_gap}"
                )

    if raw_digests is not None:
        digest_to_split: dict[str, str] = {}
        for s_name, s_ids in splits.items():
            for sid in s_ids:
                dg = raw_digests.get(sid)
                if dg is None:
                    continue
                if dg in digest_to_split and digest_to_split[dg] != s_name:
                    raise AssertionError(
                        f"Duplicate raw recording leakage across {digest_to_split[dg]} and {s_name}: {dg[:12]}"
                    )
                digest_to_split[dg] = s_name


def split_support_summary(
    manifest: SplitManifest,
    targets: pd.DataFrame,
    label_columns: list[str],
) -> dict[str, Any]:
    """Summarize sample counts, group counts, and class support per split."""
    out: dict[str, Any] = {"policy": manifest.group_policy, "guard_gap": manifest.guard_gap, "splits": {}}
    for s_name in SPLIT_NAMES:
        s_ids = getattr(manifest, f"{s_name}_ids")
        groups = sorted({manifest.group_assignments[sid] for sid in s_ids}) if manifest.group_assignments else []
        class_sup = {
            col: {str(k): int(v) for k, v in targets.loc[s_ids, col].value_counts().sort_index().items()}
            for col in label_columns
        }
        out["splits"][s_name] = {
            "n_samples": len(s_ids),
            "n_groups": len(groups),
            "class_support": class_sup,
        }
    return out


def save_split_manifest(manifest: SplitManifest, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(manifest.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return path


def load_split_manifest(path: Path) -> SplitManifest:
    return SplitManifest.model_validate(json.loads(path.read_text(encoding="utf-8")))
