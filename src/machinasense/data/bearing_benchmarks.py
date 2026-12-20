"""Phase XII advanced bearing dataset adapters with strict bearing-disjoint & causal splits (C111-C114).

Supports:
- C111 Paderborn (K00x/KAxx/KIxx bearing-disjoint partition, CC BY 4.0)
- C112 XJTU-SY (longitudinal run-to-failure, causal windows, bearing-level separation)
- C113 FEMTO-ST / PRONOSTIA (IEEE PHM 2012 accelerated bearing degradation CSV parser)
- C114 IMS NASA/UC bearing corpus (chronological run-to-failure anomaly/degradation parser)

No fake real-world metrics: fixtures are always flagged ``acquisition_type='synthetic_fixture'``.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np


@dataclass(frozen=True)
class BearingWindowSample:
    dataset_id: str
    bearing_id: str
    condition_id: str
    file_index: int
    total_files: int
    rul_fraction: float  # 1.0 at start -> 0.0 at end of run-to-failure
    features: np.ndarray  # [rms, peak, kurtosis, skew, crest, energy_low, energy_mid, energy_high]
    acquisition_type: str


def extract_vibration_summary_features(sig: np.ndarray) -> np.ndarray:
    """Compact amplitude-aware + normalized spectral descriptors for bearing degradation/diagnosis."""
    x = np.asarray(sig, dtype=np.float64).reshape(-1)
    if x.size == 0 or not np.all(np.isfinite(x)):
        return np.zeros(8, dtype=np.float32)
    xc = x - np.mean(x)
    rms = float(np.sqrt(np.mean(xc * xc)))
    peak = float(np.max(np.abs(xc)))
    xn = xc / (rms + 1e-12)
    kurt = float(np.mean(xn**4))
    skew = float(np.mean(xn**3))
    crest = float(peak / (rms + 1e-12))
    spec = np.abs(np.fft.rfft(xn * np.hanning(xn.size)))
    spec_n = spec / (np.sum(spec) + 1e-12)
    t1, t2 = spec_n.size // 3, (2 * spec_n.size) // 3
    e_low = float(np.sum(spec_n[:t1]))
    e_mid = float(np.sum(spec_n[t1:t2]))
    e_high = float(np.sum(spec_n[t2:]))
    return np.asarray([rms, peak, kurt, skew, crest, e_low, e_mid, e_high], dtype=np.float32)


def split_bearing_disjoint(
    bearing_ids: list[str],
    *,
    train_ratio: float = 0.6,
    val_ratio: float = 0.2,
    seed: int = 42,
) -> dict[str, list[str]]:
    """Deterministic bearing-unit-disjoint split — guarantees zero observations shared across splits."""
    uniq = sorted(set(bearing_ids))
    if len(uniq) < 3:
        raise ValueError(f"Need >= 3 distinct bearing units for bearing-disjoint split, got {len(uniq)}")
    rng = np.random.default_rng(seed)
    perm = list(rng.permutation(uniq))
    n_tr = max(1, int(math.floor(len(perm) * train_ratio)))
    n_va = max(1, int(math.floor(len(perm) * val_ratio)))
    if n_tr + n_va >= len(perm):
        n_va = max(1, len(perm) - n_tr - 1)
    tr = sorted(perm[:n_tr])
    va = sorted(perm[n_tr : n_tr + n_va])
    te = sorted(perm[n_tr + n_va :])
    assert not (set(tr) & set(va)) and not (set(tr) & set(te)) and not (set(va) & set(te))
    return {"train": tr, "validation": va, "test": te}


def parse_phm2012_bearing_csv(csv_path: Path, *, horiz_col: int = 4) -> np.ndarray:
    """Parse one FEMTO-ST/PRONOSTIA ``acc_*.csv`` (supports comma or semicolon delimited rows)."""
    raw = csv_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    vals: list[float] = []
    for line in raw:
        s = line.strip()
        if not s:
            continue
        parts = s.split(";") if ";" in s else s.split(",")
        if len(parts) > horiz_col:
            try:
                vals.append(float(parts[horiz_col]))
            except ValueError:
                continue
    return np.asarray(vals, dtype=np.float32)


def parse_ims_snapshot(path: Path, *, channel: int = 0) -> np.ndarray:
    """Parse one tab-delimited NASA/IMS bearing snapshot file."""
    arr = np.loadtxt(str(path), dtype=np.float32)
    if arr.ndim == 1:
        return arr
    return arr[:, min(channel, arr.shape[1] - 1)]


def parse_xjtu_sy_csv(path: Path, *, channel: int = 0) -> np.ndarray:
    """Parse one XJTU-SY run-to-failure CSV snapshot (header row skipped)."""
    raw = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    vals: list[float] = []
    for line in raw[1:]:
        parts = line.strip().split(",")
        if len(parts) > channel:
            try:
                vals.append(float(parts[channel]))
            except ValueError:
                continue
    return np.asarray(vals, dtype=np.float32)


def build_paderborn_manifest_template(bearing_ids: list[str]) -> dict[str, Any]:
    """Documented Paderborn bearing-disjoint schema (CC BY 4.0, Zenodo record 15845309)."""
    return {
        "dataset_id": "paderborn_bearing_cc_by_4",
        "source_url": "https://zenodo.org/api/records/15845309",
        "license": "CC BY 4.0",
        "acquisition_type": "real_lab_rig",
        "split_policy": "bearing_unit_disjoint_K_KA_KI",
        "bearings": bearing_ids,
        "status": "TEMPLATE_ONLY_PENDING_FULL_RAR_DOWNLOAD",
        "manifest_digest": hashlib.sha256(",".join(sorted(bearing_ids)).encode()).hexdigest(),
    }


def make_synthetic_run_to_failure_fixture(
    dataset_id: str,
    *,
    n_bearings: int = 6,
    n_steps: int = 40,
    samples_per_step: int = 512,
    seed: int = 42,
) -> list[BearingWindowSample]:
    """Deterministic synthetic bearing degradation fixture (strictly labeled synthetic_fixture)."""
    rng = np.random.default_rng(seed)
    out: list[BearingWindowSample] = []
    t = np.linspace(0.0, 1.0, samples_per_step, dtype=np.float64)
    for b in range(n_bearings):
        bid = f"{dataset_id}_B{b + 1}"
        cond = f"cond_{b % 2}"
        # Healthy baseline + exponential late-stage impulse/RMS growth
        for i in range(n_steps):
            frac_life = i / max(1, n_steps - 1)
            sev = 0.05 + (0.0 if frac_life < 0.55 else 2.2 * ((frac_life - 0.55) / 0.45) ** 2.2)
            sig = 0.2 * np.sin(2 * np.pi * 12 * t) + sev * np.sin(2 * np.pi * 45 * t) * (1.0 + 0.5 * rng.standard_normal(samples_per_step))
            sig += (0.1 + 0.25 * sev) * rng.standard_normal(samples_per_step)
            out.append(
                BearingWindowSample(
                    dataset_id=dataset_id,
                    bearing_id=bid,
                    condition_id=cond,
                    file_index=i,
                    total_files=n_steps,
                    rul_fraction=float(1.0 - frac_life),
                    features=extract_vibration_summary_features(sig),
                    acquisition_type="synthetic_fixture",
                )
            )
    return out
