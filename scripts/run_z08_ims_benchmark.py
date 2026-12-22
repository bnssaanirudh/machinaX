"""Official NASA IMS Bearings run-disjoint degradation & anomaly benchmark (Z08 / C114).

Reads official data/raw/nasa_ims/extracted/ (Set 1, Set 2, Set 3) written by acquire_ims_official.py.
Strict chronology & run-disjoint rules (Qiu et al. 2006 / NASA Ames PCoE):
- Set 1: 4 bearings (8 channels: b1x,b1y,b2x,b2y,b3x,b3y,b4x,b4y), 2,156 snapshots (10 min apart).
  Documented end failures: Bearing 3 (inner race) & Bearing 4 (roller element).
- Set 2: 4 bearings (4 channels: b1,b2,b3,b4), 984 snapshots.
  Documented end failure: Bearing 1 (outer race).
- Set 3: 4 bearings (4 channels: b1,b2,b3,b4), 4,448 or 6,324 snapshots (check actual files on disk!).
  Documented end failure: Bearing 3 (outer race).
- Never mixes snapshots from the same run/bearing across train and test!
- Fits healthy baseline (first 20% snapshots, causal prefix) strictly per training run, and evaluates
  prospective anomaly detection, median lead time, false-alert rate on healthy early prefix, and
  monotonicity/trend correlation (Spearman) on held-out failed vs healthy bearings.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
from scipy.stats import spearmanr

IMS_ROOT = Path("data/raw/nasa_ims/extracted")
MANIFEST_IN = Path("data/raw/nasa_ims/manifest.json")
OUT_JSON = Path("artifacts/qualification/qual_20261222_z01_z20/experiment_reports/z08_ims_report.json")
RUN_DIR = Path("artifacts/runs/phase12_nasa_ims")
CACHE_PATH = Path("data/raw/nasa_ims/features_cache.npz")

# Documented NASA Ames PCoE IMS test metadata
FAILED_BEARINGS: dict[str, list[int]] = {
    "1st_test": [2, 3],  # 0-based bearing idx (B3 inner race, B4 roller element; 2 ch/bearing)
    "2nd_test": [0],     # B1 outer race (1 ch/bearing)
    "3rd_test": [2],     # B3 outer race (1 ch/bearing)
}


def _find_snapshot_dir(test_name: str) -> Path | None:
    """Find deepest directory containing timestamped ASCII snapshot files for a given IMS set."""
    candidates = [p for p in IMS_ROOT.rglob("*") if p.is_dir() and test_name in str(p).lower()]
    best: tuple[int, Path | None] = (0, None)
    for d in candidates:
        files = [f for f in d.iterdir() if f.is_file() and f.name[:4].isdigit()]
        if len(files) > best[0]:
            best = (len(files), d)
    return best[1]


def _snapshot_feats(path: Path) -> np.ndarray:
    arr = np.loadtxt(path, dtype=np.float32)
    if arr.ndim == 1:
        arr = arr[:, None]
    # Per-channel RMS, kurtosis, peak-to-peak
    rms = np.sqrt(np.mean(arr * arr, axis=0) + 1e-12)
    centered = arr - np.mean(arr, axis=0, keepdims=True)
    std = np.std(centered, axis=0) + 1e-12
    kurt = np.mean((centered / std) ** 4, axis=0)
    ptp = np.ptp(arr, axis=0)
    return np.stack([rms, kurt, ptp], axis=-1).astype(np.float32)  # (C, 3)


def _load_or_extract() -> dict[str, np.ndarray]:
    if CACHE_PATH.exists():
        with np.load(CACHE_PATH, allow_pickle=False) as z:
            return {k: z[k] for k in z.files}
    out: dict[str, np.ndarray] = {}
    for tname in ("1st_test", "2nd_test", "3rd_test"):
        sdir = _find_snapshot_dir(tname)
        if sdir is None:
            print(f"WARN: snapshot dir not found for {tname}", flush=True)
            continue
        files = sorted(f for f in sdir.iterdir() if f.is_file() and f.name[:4].isdigit())
        print(f"Parsing {tname}: {len(files)} snapshots from {sdir}", flush=True)
        rows = [_snapshot_feats(f) for f in files]
        out[tname] = np.asarray(rows, dtype=np.float32)  # (T, C, 3)
        # Keep chronological order note as ISO-like timestamps (first & last filename)
        out[f"{tname}__meta"] = np.asarray([files[0].name, files[-1].name])
    np.savez_compressed(CACHE_PATH, **out)
    return out


def _eval_run_disjoint(data: dict[str, np.ndarray]) -> dict[str, Any]:
    """Leave-one-run-out anomaly threshold calibrated strictly on OTHER runs' healthy first 20%."""
    sets = [k for k in ("1st_test", "2nd_test", "3rd_test") if k in data]
    # Reduce Set 1 (8 ch = 2 per bearing) to max per-bearing RMS ratio so all 3 sets have 4 bearings
    bearing_rms: dict[str, np.ndarray] = {}
    bearing_kurt: dict[str, np.ndarray] = {}
    for sn in sets:
        arr = data[sn]  # (T, C, 3)
        t_len, n_ch, _ = arr.shape
        if n_ch == 8:
            # Pair (x,y) per bearing by RMS magnitude sqrt(rx^2 + ry^2)
            br = np.stack([np.sqrt(arr[:, 2 * b, 0] ** 2 + arr[:, 2 * b + 1, 0] ** 2) for b in range(4)], axis=1)
            bk = np.stack([np.maximum(arr[:, 2 * b, 1], arr[:, 2 * b + 1, 1]) for b in range(4)], axis=1)
        elif n_ch == 4:
            br = arr[:, :, 0]
            bk = arr[:, :, 1]
        else:
            raise ValueError(f"Unexpected channel count {n_ch} in {sn}")
        # Strictly causal own-initial baseline (median of first min(t+1, 20) snapshots)
        norm_r = np.empty_like(br)
        for i in range(t_len):
            end = min(i + 1, 20)
            base = np.median(br[:end], axis=0) + 1e-6
            norm_r[i] = br[i] / base
        bearing_rms[sn] = norm_r
        bearing_kurt[sn] = bk

    per_run: dict[str, Any] = {}
    failed_detected = 0
    failed_total = 0
    healthy_fa_total = 0
    healthy_snaps_total = 0
    lead_fracs: list[float] = []
    lead_hours: list[float] = []

    for held in sets:
        # Calibrate p99.5 RMS-ratio threshold strictly on OTHER runs' first 20% snapshots
        other_vals = []
        for otr in sets:
            if otr == held:
                continue
            r_o = bearing_rms[otr]
            h_end = max(20, int(r_o.shape[0] * 0.2))
            other_vals.append(r_o[:h_end].ravel())
        thresh = float(np.percentile(np.concatenate(other_vals), 99.5))
        persist = 3
        r_h = bearing_rms[held]
        t_len = r_h.shape[0]
        early_end = max(20, int(t_len * 0.2))
        b_rows = []
        for bi in range(4):
            sc = r_h[:, bi]
            alarm_idx = None
            for i in range(persist - 1, t_len):
                if np.all(sc[i - persist + 1 : i + 1] > thresh):
                    alarm_idx = i
                    break
            fa = sum(1 for i in range(persist - 1, early_end) if np.all(sc[i - persist + 1 : i + 1] > thresh))
            rho, _ = spearmanr(np.arange(t_len), sc)
            is_fail = bi in FAILED_BEARINGS[held]
            healthy_fa_total += fa
            healthy_snaps_total += max(1, early_end - (persist - 1))
            if is_fail:
                failed_total += 1
                if alarm_idx is not None:
                    failed_detected += 1
                    lead_snaps = (t_len - 1) - alarm_idx
                    lead_fracs.append(lead_snaps / max(t_len, 1))
                    # IMS snapshots are taken every 10 minutes (6/hr)
                    lead_hours.append(lead_snaps / 6.0)
            b_rows.append({
                "bearing_idx": bi + 1,
                "documented_failure": is_fail,
                "alarm_idx": alarm_idx,
                "lead_snapshots": (t_len - 1 - alarm_idx) if alarm_idx is not None else None,
                "lead_hours_approx": round((t_len - 1 - alarm_idx) / 6.0, 2) if alarm_idx is not None else None,
                "early_prefix_fa_snapshots": fa,
                "rms_ratio_end": round(float(np.median(sc[-5:])), 3),
                "rms_ratio_spearman_rho": round(float(rho), 4) if np.isfinite(rho) else 0.0,
            })
        per_run[held] = {
            "n_snapshots": t_len,
            "first_file": str(data[f"{held}__meta"][0]),
            "last_file": str(data[f"{held}__meta"][1]),
            "calibrated_threshold_from_other_runs_p99_5": round(thresh, 4),
            "persistence_snapshots": persist,
            "bearings": b_rows,
        }

    return {
        "n_runs": len(sets),
        "n_total_bearings": len(sets) * 4,
        "n_documented_failures": failed_total,
        "failed_detected": failed_detected,
        "failure_detection_rate": round(failed_detected / max(failed_total, 1), 4),
        "median_lead_hours_approx": round(float(np.median(lead_hours)), 2) if lead_hours else None,
        "median_lead_life_fraction": round(float(np.median(lead_fracs)), 4) if lead_fracs else None,
        "early_prefix_fa_rate_per_snapshot": round(healthy_fa_total / max(healthy_snaps_total, 1), 4),
        "per_run": per_run,
    }


def main() -> int:
    if not MANIFEST_IN.exists():
        raise FileNotFoundError(f"Missing {MANIFEST_IN}; run acquire_ims_official.py first.")
    man = json.loads(MANIFEST_IN.read_text(encoding="utf-8"))
    data = _load_or_extract()
    summary = _eval_run_disjoint(data)
    report = {
        "ticket": "Z08_C114_nasa_ims_official",
        "dataset_id": "nasa_ims_bearings_official",
        "source_url": man["source_url"],
        "zip_sha256": man["sha256"],
        "acquisition_type": "real_lab_rig",
        "license": man["license"],
        "evaluation_type": "run_disjoint_prospective_anomaly_and_degradation",
        "note_rul_scope": "IMS has only 3 run-to-failure sets (4 documented failed bearings); insufficient independent failure trajectories for supervised ML RUL generalization, so we rigorously evaluate leave-one-run-out prospective degradation/anomaly detection instead of overclaiming RUL.",
        "results": summary,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (RUN_DIR / "ims_summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "per_run"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
