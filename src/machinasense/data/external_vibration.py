"""Independent measured vibration corpus adapter — Paderborn Bearing Dataset (C61).

Verified metadata from official Zenodo record 15845309 (CC BY 4.0):
- 32 bearing test units (healthy K001-K006, outer-ring damage KAxx, inner-ring damage KIxx).
- Source files distributed as ~160-175 MB RAR archives (~5 GB total).
- NEVER coerce bearing fault labels into hydraulic component semantics.
- Split strictly by physical bearing unit ID (never overlapping signal windows).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from machinasense.data.splits import assert_no_split_leakage, make_group_split
from machinasense.hashing import sha256_file
from machinasense.schemas import AcquisitionType, ChannelSpec, DatasetManifest, SplitManifest

PADERBORN_DATASET_ID = "external_vibration_paderborn"
PADERBORN_ZENODO_RECORD = "https://zenodo.org/api/records/15845309"
PADERBORN_LICENSE = "CC BY 4.0 (verified via Zenodo API record 15845309)"
PADERBORN_CLASSES = ("healthy", "outer_ring_damage", "inner_ring_damage")


@dataclass(frozen=True)
class BearingWindow:
    sample_id: str
    bearing_unit_id: str
    vibration: np.ndarray  # (L,)
    sampling_rate_hz: float
    label: str  # kept separate when feeding models


def check_paderborn_availability(raw_dir: Path) -> dict[str, Any]:
    """Audit local availability without triggering unapproved multi-GB RAR downloads."""
    target_dir = raw_dir / PADERBORN_DATASET_ID
    rar_files = sorted(target_dir.glob("*.rar")) if target_dir.is_dir() else []
    extracted_mats = sorted(target_dir.rglob("*.mat")) if target_dir.is_dir() else []
    if not extracted_mats:
        return {
            "status": "BLOCKED",
            "dataset_id": PADERBORN_DATASET_ID,
            "verified_source": PADERBORN_ZENODO_RECORD,
            "verified_license": PADERBORN_LICENSE,
            "local_rar_count": len(rar_files),
            "local_mat_count": 0,
            "blocker": (
                "Full Paderborn corpus (~5 GB RAR archives across ~32 bearing units) not present locally "
                "and requires explicit approval + unrar tool (no RAR extractor in Python stdlib)."
            ),
            "fixture_fallback_available": True,
        }
    return {
        "status": "AVAILABLE",
        "dataset_id": PADERBORN_DATASET_ID,
        "local_mat_count": len(extracted_mats),
    }


def infer_paderborn_label(bearing_unit_id: str) -> str:
    """Infer bearing condition class from documented Paderborn unit prefix."""
    uid = bearing_unit_id.upper()
    if uid.startswith("KA"):
        return "outer_ring_damage"
    if uid.startswith("KI"):
        return "inner_ring_damage"
    if uid.startswith("K0"):
        return "healthy"
    raise ValueError(f"Unknown Paderborn bearing unit ID prefix: '{bearing_unit_id}'")


def build_paderborn_fixture(
    out_dir: Path,
    *,
    n_units_per_class: int = 4,
    windows_per_unit: int = 6,
    window_len: int = 256,
    seed: int = 42,
) -> tuple[Path, DatasetManifest, list[BearingWindow]]:
    """Build a small deterministic bearing-vibration fixture strictly labeled synthetic_fixture."""
    rng = np.random.default_rng(seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    windows: list[BearingWindow] = []
    unit_specs = (
        [f"K0{i:02d}" for i in range(1, n_units_per_class + 1)]
        + [f"KA{i:02d}" for i in range(1, n_units_per_class + 1)]
        + [f"KI{i:02d}" for i in range(1, n_units_per_class + 1)]
    )
    t = np.linspace(0.0, 0.04, window_len, dtype=np.float32)
    arrays: dict[str, np.ndarray] = {}
    meta_rows: list[dict[str, Any]] = []
    for uid in unit_specs:
        lbl = infer_paderborn_label(uid)
        freq = 80.0 if lbl == "healthy" else (140.0 if lbl == "outer_ring_damage" else 210.0)
        amp = 1.0 if lbl == "healthy" else 1.8
        for w_i in range(windows_per_unit):
            sid = f"{uid}_w{w_i:02d}"
            phase = float(rng.uniform(0.0, 2.0 * np.pi))
            sig = (amp * np.sin(2.0 * np.pi * freq * t + phase) + rng.normal(0.0, 0.35, window_len)).astype(
                np.float32
            )
            windows.append(BearingWindow(sid, uid, sig, 6400.0, lbl))
            arrays[sid] = sig
            meta_rows.append({"sample_id": sid, "bearing_unit_id": uid, "label": lbl})

    npz_path = out_dir / "vibration_fixture.npz"
    np.savez(npz_path, **arrays)  # type: ignore[arg-type]
    meta_path = out_dir / "metadata.json"
    meta_path.write_text(json.dumps(meta_rows, indent=2) + "\n", encoding="utf-8")

    manifest = DatasetManifest(
        source_id="fixture_vibration",
        version=f"paderborn-fixture-seed{seed}",
        license="Internal synthetic test fixture (modeled on Paderborn schema only)",
        source_url="local://synthetic_fixture/paderborn_bearing",
        acquisition_type=AcquisitionType.SYNTHETIC_FIXTURE,
        downloaded_at="2026-12-20T00:00:00Z",
        file_hashes={
            "vibration_fixture.npz": sha256_file(npz_path),
            "metadata.json": sha256_file(meta_path),
        },
        schema={
            "vibration_1": ChannelSpec(
                name="vibration_1",
                unit="m/s^2",
                sampling_rate_hz=6400.0,
                expected_length=window_len,
                description="[SYNTHETIC FIXTURE] Bearing housing acceleration",
            )
        },
        units={"vibration_1": "m/s^2"},
        n_samples=len(windows),
        grouping_notes="Dedicated bearing-unit-level group split; zero label coercion to hydraulic task.",
        limitations=["SYNTHETIC FIXTURE ONLY — real Paderborn RAR corpus not yet downloaded."],
    )
    (out_dir / "dataset_manifest.json").write_text(
        json.dumps(manifest.model_dump(by_alias=True, mode="json"), indent=2) + "\n", encoding="utf-8"
    )
    return out_dir, manifest, windows


def make_bearing_unit_split(
    manifest: DatasetManifest,
    windows: list[BearingWindow],
    *,
    seed: int = 42,
) -> SplitManifest:
    sids = [w.sample_id for w in windows]
    gids = [w.bearing_unit_id for w in windows]
    split = make_group_split(
        manifest.source_id,
        manifest.digest(),
        sids,
        gids,
        seed=seed,
        group_policy="bearing_unit_id_disjoint",
        limitations=["Separate bearing-fault taxonomy; no cross-domain coercion to hydraulic classes."],
    )
    assert_no_split_leakage(split)
    return split
