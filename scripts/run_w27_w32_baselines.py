"""W26 cross-corpus leakage audit + W27/W32 causal naive RUL baselines on official NASA C-MAPSS."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.metrics import mean_absolute_error, root_mean_squared_error

from machinasense.data.cmapss import parse_cmapss_train
from machinasense.data.leakage_checker import audit_split_disjointness
from machinasense.hashing import sha256_file


def run_w26_leakage_audit() -> dict[str, Any]:
    out: dict[str, Any] = {}
    sp = json.loads(Path("artifacts/runs/stage1_uci447_seed42/split_manifest.json").read_text(encoding="utf-8"))
    splits = {
        "train": sp["train_ids"],
        "val": sp["validation_ids"],
        "cal": sp["calibration_ids"],
        "test": sp["test_ids"],
    }
    ordered = {k: [int(s.rsplit("_c", 1)[1]) for s in v] for k, v in splits.items()}
    out["uci_hydraulic_447"] = audit_split_disjointness(
        splits, guard_gap_expected=int(sp.get("guard_gap", 2)), ordered_indices_by_split=ordered
    )
    out["uci_hydraulic_447"]["split_sha256"] = sp["sha256"]

    # Negative control: intentionally contaminated split MUST FAIL
    bad_ctrl = audit_split_disjointness(
        {"train": ["c001", "c002"], "test": ["c002", "c003"]},
        feature_columns=["PS1", "stable_flag"],
    )
    out["negative_control_contaminated"] = {"expected_ok": False, "actual": bad_ctrl, "caught": not bad_ctrl["ok"]}

    # Verify sparse PHM2012 bearing-disjoint split
    p12 = json.loads(Path("artifacts/runs/phase12_research/phase12_summary.json").read_text(encoding="utf-8"))
    bsp = p12["C113_femto_phm2012_sparse"]["bearing_disjoint_split"]
    out["femto_phm2012_sparse"] = audit_split_disjointness(bsp, groups_by_split=bsp)
    return out


def run_w27_w32_cmapss_naive_baselines() -> dict[str, Any]:
    cm_sum = json.loads(Path("artifacts/runs/stage4_cmapss/cmapss_summary.json").read_text(encoding="utf-8"))
    out: dict[str, Any] = {}
    for sub in ("FD001", "FD002", "FD003", "FD004"):
        tr_p = sorted(Path("data/raw/nasa_cmapss").rglob(f"train_{sub}.txt"))[0]
        te_p = sorted(Path("data/raw/nasa_cmapss").rglob(f"test_{sub}.txt"))[0]
        rul_p = sorted(Path("data/raw/nasa_cmapss").rglob(f"RUL_{sub}.txt"))[0]
        tr_df = parse_cmapss_train(tr_p)
        te_df = parse_cmapss_train(te_p)
        y_true = np.loadtxt(str(rul_p), dtype=np.float64)

        # Causal naive baseline 1: train-only median total engine life minus observed elapsed cycles (clipped >= 0)
        tr_lives = tr_df.groupby("engine_id")["cycle"].max().to_numpy(dtype=np.float64)
        med_life = float(np.median(tr_lives))
        mean_life = float(np.mean(tr_lives))
        te_elapsed = te_df.groupby("engine_id")["cycle"].max().sort_index().to_numpy(dtype=np.float64)
        pred_med_life = np.maximum(0.0, med_life - te_elapsed)
        pred_mean_life = np.maximum(0.0, mean_life - te_elapsed)
        # Constant baseline: train-only mean RUL across all training cycles
        tr_ruls = tr_df.groupby("engine_id")["cycle"].transform("max") - tr_df["cycle"]
        pred_const = np.full_like(y_true, float(np.mean(tr_ruls)))

        hgbr_rmse = cm_sum["subsets"][sub]["models"]["hist_gbr"]["unit_final"]["rmse"]
        out[sub] = {
            "n_test_engines": int(len(y_true)),
            "train_median_life_cycles": round(med_life, 1),
            "naive_const_mean_rul": {
                "rmse": round(float(root_mean_squared_error(y_true, pred_const)), 2),
                "mae": round(float(mean_absolute_error(y_true, pred_const)), 2),
            },
            "naive_median_life_minus_elapsed": {
                "rmse": round(float(root_mean_squared_error(y_true, pred_med_life)), 2),
                "mae": round(float(mean_absolute_error(y_true, pred_med_life)), 2),
            },
            "naive_mean_life_minus_elapsed": {
                "rmse": round(float(root_mean_squared_error(y_true, pred_mean_life)), 2),
                "mae": round(float(mean_absolute_error(y_true, pred_mean_life)), 2),
            },
            "hist_gbr_reference_rmse": round(float(hgbr_rmse), 2),
            "hgbr_beats_all_naive": bool(hgbr_rmse < min(
                root_mean_squared_error(y_true, pred_const),
                root_mean_squared_error(y_true, pred_med_life),
                root_mean_squared_error(y_true, pred_mean_life),
            )),
            "rul_file_sha256": sha256_file(rul_p),
        }
    return out


def main() -> int:
    qdir = Path("artifacts/qualification/qual_20261221_v030/experiment_reports")
    qdir.mkdir(parents=True, exist_ok=True)
    rep = {
        "w26_leakage_audit": run_w26_leakage_audit(),
        "w27_w32_cmapss_naive_baselines": run_w27_w32_cmapss_naive_baselines(),
    }
    out_p = qdir / "w26_w27_w32_report.json"
    out_p.write_text(json.dumps(rep, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(rep, indent=2))
    all_ok = rep["w26_leakage_audit"]["uci_hydraulic_447"]["ok"] and rep["w26_leakage_audit"]["negative_control_contaminated"]["caught"] and rep["w26_leakage_audit"]["femto_phm2012_sparse"]["ok"]
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
