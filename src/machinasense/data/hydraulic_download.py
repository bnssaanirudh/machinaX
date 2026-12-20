"""Idempotent UCI Hydraulic Systems downloader and deterministic offline fixture builder (C03)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import numpy as np

from machinasense.data.hydraulic_spec import (
    FIXTURE_CHANNEL_BASE,
    HYDRAULIC_CHANNEL_ORDER,
    HYDRAULIC_CHANNELS,
    HYDRAULIC_CLASS_MAP,
    HYDRAULIC_DATASET_ID,
    HYDRAULIC_FIXTURE_ID,
    HYDRAULIC_LICENSE,
    HYDRAULIC_SOURCE_URL,
)
from machinasense.data.safe_extract import safe_extract_zip
from machinasense.hashing import sha256_file
from machinasense.schemas import AcquisitionType, ChannelSpec, DatasetManifest

REQUIRED_HYDRAULIC_FILES: tuple[str, ...] = tuple(f"{c}.txt" for c in HYDRAULIC_CHANNEL_ORDER) + (
    "profile.txt",
)


def _utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _write_manifest(manifest: DatasetManifest, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(manifest.model_dump(by_alias=True, mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return path


def _locate_data_root(extracted_dir: Path) -> Path:
    if (extracted_dir / "profile.txt").is_file():
        return extracted_dir
    for candidate in extracted_dir.rglob("profile.txt"):
        return candidate.parent
    raise FileNotFoundError(f"profile.txt not found inside extracted directory {extracted_dir}")


def download_hydraulic_dataset(
    raw_dir: Path,
    *,
    url: str = HYDRAULIC_SOURCE_URL,
    timeout_s: float = 120.0,
    expected_zip_sha256: str | None = None,
    force: bool = False,
) -> tuple[Path, DatasetManifest]:
    """Download, verify SHA-256, safely extract, and write DatasetManifest for UCI 447."""
    dataset_dir = raw_dir / HYDRAULIC_DATASET_ID
    zip_path = dataset_dir / "hydraulic_systems.zip"
    extract_dir = dataset_dir / "extracted"
    manifest_path = dataset_dir / "dataset_manifest.json"
    dataset_dir.mkdir(parents=True, exist_ok=True)

    # Idempotent reuse when manifest and extracted files already exist and match hashes
    if not force and manifest_path.is_file():
        manifest = DatasetManifest.model_validate_json_file(manifest_path)
        data_root = _locate_data_root(extract_dir)
        all_ok = all(
            (data_root / fname).is_file() and sha256_file(data_root / fname) == fhash
            for fname, fhash in manifest.file_hashes.items()
            if fname != "hydraulic_systems.zip"
        )
        if all_ok:
            return data_root, manifest

    if force or not zip_path.is_file():
        with httpx.stream("GET", url, follow_redirects=True, timeout=timeout_s) as resp:
            resp.raise_for_status()
            tmp_path = zip_path.with_suffix(".zip.part")
            with tmp_path.open("wb") as fh:
                for chunk in resp.iter_bytes(chunk_size=1024 * 1024):
                    fh.write(chunk)
            tmp_path.replace(zip_path)

    zip_hash = sha256_file(zip_path)
    if expected_zip_sha256 and zip_hash.lower() != expected_zip_sha256.lower():
        raise ValueError(
            f"Downloaded zip SHA-256 mismatch: got {zip_hash}, expected {expected_zip_sha256}"
        )

    safe_extract_zip(zip_path, extract_dir)
    data_root = _locate_data_root(extract_dir)

    missing = [f for f in REQUIRED_HYDRAULIC_FILES if not (data_root / f).is_file()]
    if missing:
        raise FileNotFoundError(f"Missing expected hydraulic files after extraction: {missing}")

    file_hashes: dict[str, str] = {"hydraulic_systems.zip": zip_hash}
    for fname in sorted(REQUIRED_HYDRAULIC_FILES):
        file_hashes[fname] = sha256_file(data_root / fname)

    with (data_root / "profile.txt").open("r", encoding="utf-8") as fh:
        n_cycles = sum(1 for line in fh if line.strip())

    manifest = DatasetManifest(
        source_id=HYDRAULIC_DATASET_ID,
        version="uci-447-raw",
        license=HYDRAULIC_LICENSE,
        source_url=url,
        acquisition_type=AcquisitionType.REAL_LAB_RIG,
        downloaded_at=_utc_now_iso(),
        file_hashes=file_hashes,
        schema=HYDRAULIC_CHANNELS,
        missing_value_convention="NaN or blank; verified by parser",
        units={name: spec.unit for name, spec in HYDRAULIC_CHANNELS.items()},
        n_samples=n_cycles,
        grouping_notes=(
            "Dataset provides ordered 60s cycles without explicit independent physical rig-run IDs. "
            "Use contiguous chronological blocks with conservative guard gaps."
        ),
        limitations=[
            "Experimental hydraulic test rig (not an industrial field fleet).",
            "Sequential autocorrelation across adjacent cycles; random splits leak.",
            "Virtual sensors CE, CP, SE are computed quantities in the test rig.",
            "stable_flag is target-side metadata and MUST NOT be used as a model input.",
        ],
    )
    _write_manifest(manifest, manifest_path)
    return data_root, manifest


def build_hydraulic_fixture(
    out_dir: Path,
    *,
    n_cycles: int = 120,
    seed: int = 42,
    rate_scale: float = 0.1,
) -> tuple[Path, DatasetManifest]:
    """Build a small deterministic synthetic hydraulic fixture matching native file structure.

    Strictly labeled ``acquisition_type=synthetic_fixture`` — NEVER real-world performance.
    Default ``rate_scale=0.1`` keeps CPU tests fast (600 / 60 / 6 samples per cycle).
    """
    rng = np.random.default_rng(seed)
    out_dir.mkdir(parents=True, exist_ok=True)

    # Create contiguous regime blocks so blocked/guard-gap splits contain all severities cleanly
    n_blocks = 12
    cycles_per_block = max(1, n_cycles // n_blocks)
    cooler_vals = [int(x) for x in HYDRAULIC_CLASS_MAP["cooler_condition"]]
    valve_vals = [int(x) for x in HYDRAULIC_CLASS_MAP["valve_condition"]]
    pump_vals = [int(x) for x in HYDRAULIC_CLASS_MAP["pump_leakage"]]
    acc_vals = [int(x) for x in HYDRAULIC_CLASS_MAP["hydraulic_accumulator"]]

    profile_rows = np.zeros((n_cycles, 5), dtype=int)
    for i in range(n_cycles):
        blk = i // cycles_per_block
        profile_rows[i, 0] = cooler_vals[blk % len(cooler_vals)]
        profile_rows[i, 1] = valve_vals[(blk + 1) % len(valve_vals)]
        profile_rows[i, 2] = pump_vals[(blk + 2) % len(pump_vals)]
        profile_rows[i, 3] = acc_vals[(blk + 3) % len(acc_vals)]
        profile_rows[i, 4] = 0 if (i % 5 != 0) else 1  # stable_flag metadata

    # Save profile.txt
    np.savetxt(out_dir / "profile.txt", profile_rows, fmt="%d", delimiter="\t")

    scaled_schema: dict[str, ChannelSpec] = {}
    for ch in HYDRAULIC_CHANNEL_ORDER:
        spec = HYDRAULIC_CHANNELS[ch]
        length = max(6, int(round(spec.expected_length * rate_scale)))
        rate = spec.sampling_rate_hz * rate_scale
        base_mean, base_std = FIXTURE_CHANNEL_BASE[ch]
        t = np.linspace(0.0, 1.0, length, dtype=np.float64)
        mat = np.zeros((n_cycles, length), dtype=np.float64)
        for i in range(n_cycles):
            c_idx = cooler_vals.index(profile_rows[i, 0]) / max(1, len(cooler_vals) - 1)
            v_idx = valve_vals.index(profile_rows[i, 1]) / max(1, len(valve_vals) - 1)
            p_idx = pump_vals.index(profile_rows[i, 2]) / max(1, len(pump_vals) - 1)
            a_idx = acc_vals.index(profile_rows[i, 3]) / max(1, len(acc_vals) - 1)

            # Distinct, subtle physics-inspired shifts per subsystem (plus noise)
            if ch in {"TS1", "TS2", "TS3", "TS4", "CE", "CP"}:
                shift = (0.5 - c_idx) * 1.4 * base_std
                slope = (0.5 - c_idx) * 0.4 * base_std * t
            elif ch in {"PS1", "PS2", "PS3", "FS1"}:
                shift = (v_idx - 0.5) * 1.2 * base_std
                slope = 0.25 * base_std * np.sin(2.0 * np.pi * (1.0 + v_idx) * t)
            elif ch in {"EPS1", "VS1", "SE"}:
                shift = (p_idx - 0.5) * 1.3 * base_std
                slope = 0.2 * base_std * np.cos(2.0 * np.pi * t)
            else:
                shift = (a_idx - 0.5) * 1.3 * base_std
                slope = 0.2 * base_std * (t - 0.5)

            mat[i] = base_mean + shift + slope + rng.normal(0.0, 0.35 * base_std, size=length)

        np.savetxt(out_dir / f"{ch}.txt", mat, fmt="%.5f", delimiter="\t")
        scaled_schema[ch] = ChannelSpec(
            name=ch,
            unit=spec.unit,
            sampling_rate_hz=rate,
            expected_length=length,
            description=f"[SYNTHETIC FIXTURE] {spec.description}",
        )

    file_hashes = {
        fname: sha256_file(out_dir / fname) for fname in sorted(REQUIRED_HYDRAULIC_FILES)
    }
    manifest = DatasetManifest(
        source_id=HYDRAULIC_FIXTURE_ID,
        version=f"fixture-seed{seed}-n{n_cycles}",
        license="Internal synthetic test fixture (no external raw data)",
        source_url="local://synthetic_fixture/hydraulic",
        acquisition_type=AcquisitionType.SYNTHETIC_FIXTURE,
        downloaded_at="2026-12-20T00:00:00Z",
        file_hashes=file_hashes,
        schema=scaled_schema,
        missing_value_convention="NaN",
        units={name: spec.unit for name, spec in scaled_schema.items()},
        n_samples=n_cycles,
        grouping_notes="Synthetic ordered cycle blocks for deterministic pipeline/unit testing only.",
        limitations=[
            "SYNTHETIC FIXTURE ONLY — never report fixture metrics as measured hydraulic results."
        ],
    )
    _write_manifest(manifest, out_dir / "dataset_manifest.json")
    return out_dir, manifest
