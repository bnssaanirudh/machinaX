"""Executable cross-corpus split & target-leakage auditor (W26)."""

from __future__ import annotations

from typing import Any

from machinasense.schemas import FORBIDDEN_LEAKAGE_KEYS


def audit_split_disjointness(
    splits: dict[str, list[str]],
    *,
    groups_by_split: dict[str, list[str]] | None = None,
    feature_columns: list[str] | None = None,
    guard_gap_expected: int = 0,
    ordered_indices_by_split: dict[str, list[int]] | None = None,
) -> dict[str, Any]:
    """Audit splits for ID overlap, group overlap, forbidden leakage features, and guard-gap violations."""
    errors: list[str] = []
    names = sorted(splits.keys())
    for i, a in enumerate(names):
        sa = set(splits[a])
        if len(sa) != len(splits[a]):
            errors.append(f"DUPLICATE_IDS_IN_{a}")
        for b in names[i + 1 :]:
            ov = sa & set(splits[b])
            if ov:
                errors.append(f"ID_OVERLAP:{a}&{b}:{len(ov)}")
    if groups_by_split:
        gnames = sorted(groups_by_split.keys())
        for i, a in enumerate(gnames):
            ga = set(groups_by_split[a])
            for b in gnames[i + 1 :]:
                gov = ga & set(groups_by_split[b])
                if gov:
                    errors.append(f"GROUP_OVERLAP:{a}&{b}:{len(gov)}")
    if feature_columns:
        bad = sorted(set(feature_columns) & FORBIDDEN_LEAKAGE_KEYS)
        if bad:
            errors.append(f"FORBIDDEN_LEAKAGE_COLUMNS:{','.join(bad)}")
    if guard_gap_expected > 0 and ordered_indices_by_split:
        onames = sorted(ordered_indices_by_split.keys())
        for i, a in enumerate(onames):
            ia = sorted(ordered_indices_by_split[a])
            for b in onames[i + 1 :]:
                ib = sorted(ordered_indices_by_split[b])
                min_dist = min((abs(x - y) for x in ia for y in ib), default=guard_gap_expected + 1)
                if min_dist <= guard_gap_expected:
                    errors.append(f"GUARD_GAP_VIOLATION:{a}&{b}:min_dist={min_dist}<=gap={guard_gap_expected}")
    return {"ok": len(errors) == 0, "errors": errors, "splits_checked": names}
