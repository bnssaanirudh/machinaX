"""Official Case Western Reserve University (CWRU) 12 kHz Drive End Bearing Adapter (C61, C65).

Source: https://engineering.case.edu/bearingdatacenter/ (verified HTTP 200 direct .mat links).
License note: Official portal states Copyright Case Western Reserve University with no formal
CC license string; free academic/research use with citation. Raw .mat files are gitignored.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from scipy.io import loadmat

from machinasense.data.splits import assert_no_split_leakage
from machinasense.hashing import sha256_file
from machinasense.schemas import AcquisitionType, ChannelSpec, DatasetManifest, SplitManifest

CWRU_BASE_URL = "https://engineering.case.edu/sites/default/files"
CWRU_CLASSES: tuple[str, ...] = ("normal", "inner_race", "ball", "outer_race")

# Verified directly from engineering.case.edu HTML tables on 2026-12-20
# Tuple: (file_id, label, fault_diameter_in, load_hp, rpm)
CWRU_FILE_TABLE: tuple[tuple[int, str, float, int, int], ...] = (
    # Normal baseline
    (97, "normal", 0.0, 0, 1797),
    (98, "normal", 0.0, 1, 1772),
    (99, "normal", 0.0, 2, 1750),
    (100, "normal", 0.0, 3, 1730),
    # 0.007" faults (DE 12 kHz)
    (105, "inner_race", 0.007, 0, 1797),
    (106, "inner_race", 0.007, 1, 1772),
    (107, "inner_race", 0.007, 2, 1750),
    (108, "inner_race", 0.007, 3, 1730),
    (118, "ball", 0.007, 0, 1797),
    (119, "ball", 0.007, 1, 1772),
    (120, "ball", 0.007, 2, 1750),
    (121, "ball", 0.007, 3, 1730),
    (130, "outer_race", 0.007, 0, 1797),
    (131, "outer_race", 0.007, 1, 1772),
    (132, "outer_race", 0.007, 2, 1750),
    (133, "outer_race", 0.007, 3, 1730),
    # 0.014" faults (DE 12 kHz)
    (169, "inner_race", 0.014, 0, 1797),
    (170, "inner_race", 0.014, 1, 1772),
    (171, "inner_race", 0.014, 2, 1750),
    (172, "inner_race", 0.014, 3, 1730),
    (185, "ball", 0.014, 0, 1797),
    (186, "ball", 0.014, 1, 1772),
    (187, "ball", 0.014, 2, 1750),
    (188, "ball", 0.014, 3, 1730),
    (197, "outer_race", 0.014, 0, 1797),
    (198, "outer_race", 0.014, 1, 1772),
    (199, "outer_race", 0.014, 2, 1750),
    (200, "outer_race", 0.014, 3, 1730),
)


@dataclass
class CWRUDataset:
    manifest: DatasetManifest
    split: SplitManifest
    X: np.ndarray  # (N, 1, window_len) float32
    y: np.ndarray  # (N,) int64 index into CWRU_CLASSES
    sample_ids: list[str]
    group_ids: list[str]  # load_{hp}HP_{file_id}
    loads_hp: np.ndarray


def download_cwru_subset(raw_dir: Path, *, timeout_s: float = 60.0) -> tuple[Path, DatasetManifest]:
    dest = raw_dir / "external_vibration_cwru" / "files"
    dest.mkdir(parents=True, exist_ok=True)
    hashes: dict[str, str] = {}

    for fid, _, _, _, _ in CWRU_FILE_TABLE:
        fpath = dest / f"{fid}.mat"
        if not fpath.is_file() or fpath.stat().st_size == 0:
            url = f"{CWRU_BASE_URL}/{fid}.mat"
            with httpx.stream("GET", url, follow_redirects=True, timeout=timeout_s) as r:
                r.raise_for_status()
                tmp = fpath.with_suffix(".mat.part")
                with tmp.open("wb") as fh:
                    for chunk in r.iter_bytes(65536):
                        fh.write(chunk)
                tmp.replace(fpath)
        hashes[f"{fid}.mat"] = sha256_file(fpath)

    manifest = DatasetManifest(
        source_id="external_vibration_cwru",
        version="cwru-12k-de-28files-v1",
        license="Copyright Case Western Reserve University (no formal CC string; academic research use with citation)",
        source_url="https://engineering.case.edu/bearingdatacenter/",
        acquisition_type=AcquisitionType.REAL_LAB_RIG,
        downloaded_at=datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        file_hashes=hashes,
        schema={
            "DE_time": ChannelSpec(
                name="DE_time",
                unit="g",
                sampling_rate_hz=12000.0,
                expected_length=1024,
                description="Drive-end accelerometer time series (12 kHz; normal baseline native 48 kHz/12 kHz)",
            )
        },
        units={"DE_time": "g"},
        n_samples=len(CWRU_FILE_TABLE),
        grouping_notes="Split strictly by motor load HP (0=train, 1=val, 2=cal, 3=test); zero .mat recording overlap.",
        limitations=[
            "Experimental bearing test rig (seeded EDM faults), not industrial field fleet.",
            "Same physical seeded fault diameters recur across motor loads 0-3 HP; load-disjoint evaluates operating-load shift, NOT unseen bearing units.",
            "No formal CC license string published on official portal; raw .mat files are gitignored.",
            "Normal baseline files (97-100) are included strictly as healthy references; never coerce labels to hydraulic components.",
        ],
    )
    m_path = dest.parent / "dataset_manifest.json"
    m_path.write_text(
        json.dumps(manifest.model_dump(by_alias=True, mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return dest, manifest


def load_cwru_windows(
    files_dir: Path,
    manifest: DatasetManifest,
    *,
    window_len: int = 1024,
    max_windows_per_file: int = 80,
) -> CWRUDataset:
    """Parse CWRU .mat files into non-overlapping windows with load-disjoint SplitManifest."""
    xs: list[np.ndarray] = []
    ys: list[int] = []
    sids: list[str] = []
    gids: list[str] = []
    loads: list[int] = []
    split_ids: dict[str, list[str]] = {"train": [], "validation": [], "calibration": [], "test": []}
    group_assign: dict[str, str] = {}
    load_to_split = {0: "train", 1: "validation", 2: "calibration", 3: "test"}

    for fid, label, _diam, load_hp, _rpm in CWRU_FILE_TABLE:
        fpath = files_dir / f"{fid}.mat"
        if sha256_file(fpath) != manifest.file_hashes[f"{fid}.mat"]:
            raise ValueError(f"SHA-256 mismatch on CWRU file {fid}.mat")
        mat = loadmat(str(fpath))
        de_keys = [k for k in mat if k.endswith("_DE_time")]
        if not de_keys:
            raise ValueError(f"No *_DE_time key found in {fpath}; keys={list(mat.keys())}")
        sig = np.asarray(mat[de_keys[0]], dtype=np.float32).reshape(-1)
        n_win = min(max_windows_per_file, len(sig) // window_len)
        cls_idx = CWRU_CLASSES.index(label)
        s_name = load_to_split[load_hp]
        gid = f"load_{load_hp}hp_f{fid}"
        for w_i in range(n_win):
            seg = sig[w_i * window_len : (w_i + 1) * window_len]
            if not np.all(np.isfinite(seg)):
                continue
            sid = f"cwru_{fid}_w{w_i:03d}"
            xs.append(seg[None, :])
            ys.append(cls_idx)
            sids.append(sid)
            gids.append(gid)
            loads.append(load_hp)
            split_ids[s_name].append(sid)
            group_assign[sid] = gid

    split = SplitManifest(
        dataset_id=manifest.source_id,
        dataset_manifest_hash=manifest.digest(),
        group_policy="load_hp_disjoint_0tr_1va_2ca_3te",
        guard_gap=0,
        seed=42,
        train_ids=split_ids["train"],
        validation_ids=split_ids["validation"],
        calibration_ids=split_ids["calibration"],
        test_ids=split_ids["test"],
        group_assignments=group_assign,
        limitations=list(manifest.limitations),
    ).with_computed_sha256()
    assert_no_split_leakage(split)

    return CWRUDataset(
        manifest=manifest,
        split=split,
        X=np.asarray(xs, dtype=np.float32),
        y=np.asarray(ys, dtype=np.int64),
        sample_ids=sids,
        group_ids=gids,
        loads_hp=np.asarray(loads, dtype=int),
    )


def summarize_cwru_provenance(cwru: CWRUDataset) -> dict[str, Any]:
    return {
        "dataset_id": cwru.manifest.source_id,
        "acquisition_type": cwru.manifest.acquisition_type.value,
        "manifest_digest": cwru.manifest.digest(),
        "split_sha256": cwru.split.sha256,
        "n_windows_total": int(len(cwru.sample_ids)),
        "split_counts": {
            s: len(getattr(cwru.split, f"{s}_ids"))
            for s in ("train", "validation", "calibration", "test")
        },
        "classes": list(CWRU_CLASSES),
    }
