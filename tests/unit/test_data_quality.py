"""Dataset quality & security tests (C09): ZipSlip, corrupt files, missing channels, hash tampering."""

from __future__ import annotations

import zipfile
from pathlib import Path

import numpy as np
import pytest

from machinasense.data.hydraulic_download import build_hydraulic_fixture
from machinasense.data.hydraulic_parser import HydraulicParseError, parse_hydraulic_dataset
from machinasense.data.safe_extract import UnsafeArchiveError, safe_extract_zip


def test_safe_extract_rejects_path_traversal_and_absolute_paths(tmp_path: Path) -> None:
    evil_zip = tmp_path / "evil_traversal.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../escape.txt", "boom")
    with pytest.raises(UnsafeArchiveError, match="traversal"):
        safe_extract_zip(evil_zip, tmp_path / "out1")

    abs_zip = tmp_path / "evil_abs.zip"
    with zipfile.ZipFile(abs_zip, "w") as zf:
        zf.writestr("/etc/passwd", "boom")
    with pytest.raises(UnsafeArchiveError, match="Absolute"):
        safe_extract_zip(abs_zip, tmp_path / "out2")

    drive_zip = tmp_path / "evil_drive.zip"
    with zipfile.ZipFile(drive_zip, "w") as zf:
        zf.writestr("C:/Windows/win.ini", "boom")
    with pytest.raises(UnsafeArchiveError, match="Absolute|drive"):
        safe_extract_zip(drive_zip, tmp_path / "out3")

    sym_zip = tmp_path / "evil_symlink.zip"
    with zipfile.ZipFile(sym_zip, "w") as zf:
        zi = zipfile.ZipInfo("link.txt")
        zi.external_attr = 0o120777 << 16  # S_IFLNK
        zf.writestr(zi, "/tmp/target")
    with pytest.raises(UnsafeArchiveError, match="Symlink"):
        safe_extract_zip(sym_zip, tmp_path / "out4")


def test_safe_extract_accepts_valid_archive(tmp_path: Path) -> None:
    good = tmp_path / "good.zip"
    with zipfile.ZipFile(good, "w") as zf:
        zf.writestr("nested/hello.txt", "ok")
    out = safe_extract_zip(good, tmp_path / "extract")
    assert len(out) == 1
    assert (tmp_path / "extract" / "nested" / "hello.txt").read_text(encoding="utf-8") == "ok"


def test_parser_detects_tampered_hash_missing_channel_and_illegal_label(tmp_path: Path) -> None:
    d_dir, manifest = build_hydraulic_fixture(tmp_path / "fix", n_cycles=24, seed=7, rate_scale=0.1)
    # Tamper PS1.txt
    ps1 = d_dir / "PS1.txt"
    orig = ps1.read_text(encoding="utf-8")
    ps1.write_text(orig + "\n", encoding="utf-8")
    with pytest.raises(HydraulicParseError, match="SHA-256 mismatch"):
        parse_hydraulic_dataset(d_dir, manifest, verify_hashes=True)

    # Restore and corrupt column length
    ps1.write_text("1.0\t2.0\n" * 24, encoding="utf-8")
    with pytest.raises(HydraulicParseError, match="length mismatch"):
        parse_hydraulic_dataset(d_dir, manifest, verify_hashes=False)

    # Missing channel file
    ps1.unlink()
    with pytest.raises(HydraulicParseError, match="Missing sensor file"):
        parse_hydraulic_dataset(d_dir, manifest, verify_hashes=False)

    # Corrupt profile.txt illegal severity value
    d2, m2 = build_hydraulic_fixture(tmp_path / "fix2", n_cycles=24, seed=7, rate_scale=0.1)
    prof = np.loadtxt(d2 / "profile.txt", dtype=int)
    prof[0, 0] = 999  # illegal cooler condition
    np.savetxt(d2 / "profile.txt", prof, fmt="%d", delimiter="\t")
    with pytest.raises(HydraulicParseError, match="Illegal label"):
        parse_hydraulic_dataset(d2, m2, verify_hashes=False)


def test_parser_separates_targets_and_marks_nan_masks(tmp_path: Path) -> None:
    d_dir, manifest = build_hydraulic_fixture(tmp_path / "fix_nan", n_cycles=24, seed=11, rate_scale=0.1)
    vs1 = np.loadtxt(d_dir / "VS1.txt")
    vs1[0, 2] = np.nan
    np.savetxt(d_dir / "VS1.txt", vs1, fmt="%.5f", delimiter="\t")
    parsed = parse_hydraulic_dataset(d_dir, manifest, verify_hashes=False)
    assert not parsed.channel_masks["VS1"][0, 2]
    assert np.isnan(parsed.channel_arrays["VS1"][0, 2])
    cycles = parsed.to_sensor_cycles([0, 1])
    assert "stable_flag" not in cycles[0].channels
    assert "cooler_condition" not in cycles[0].channels
    assert cycles[0].quality_flags["contains_missing"] is True
    assert cycles[1].quality_flags["contains_missing"] is False
