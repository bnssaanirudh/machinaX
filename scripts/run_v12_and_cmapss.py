"""Execute real NASA C-MAPSS (FD001-FD004, official test + RUL) and Protocol v1.2 augmented fusion."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.dummy import DummyRegressor
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler

from machinasense.data.cmapss import (
    CMAPSS_COLUMNS,
    build_causal_windows,
    calibrate_engine_conformal,
    parse_cmapss_train,
    phm08_asymmetric_score,
    split_engines,
)
from machinasense.hashing import sha256_file
from machinasense.models.stage6_v12_aug import run_v12_augmented_fusion


def run_official_cmapss_suite(data_dir: Path, output_dir: Path, seed: int = 42) -> dict[str, Any]:
    """Evaluate FD001-FD004 strictly by engine ID using official test_FD00x + RUL_FD00x ground truth."""
    output_dir.mkdir(parents=True, exist_ok=True)
    feat_cols = ["op_setting_1", "op_setting_2", "op_setting_3"] + [f"sensor_{i}" for i in range(1, 22)]
    subsets_report: dict[str, Any] = {}

    for subset in ("FD001", "FD002", "FD003", "FD004"):
        tr_path = data_dir / f"train_{subset}.txt"
        te_path = data_dir / f"test_{subset}.txt"
        rul_path = data_dir / f"RUL_{subset}.txt"
        df_tr = parse_cmapss_train(tr_path)
        df_te = pd.read_csv(te_path, sep=r"\s+", header=None).iloc[:, :26].copy()
        df_te.columns = CMAPSS_COLUMNS
        df_te["engine_id"] = df_te["engine_id"].astype(int)
        df_te["cycle"] = df_te["cycle"].astype(int)
        rul_gt = pd.read_csv(rul_path, sep=r"\s+", header=None).iloc[:, 0].to_numpy(dtype=np.float32)

        n_test_engines = int(df_te["engine_id"].nunique())
        if len(rul_gt) != n_test_engines:
            raise ValueError(f"{subset}: RUL_gt len {len(rul_gt)} != test engines {n_test_engines}")
        # Compute uncapped per-cycle ground truth on test engines using official end-of-sequence RUL
        max_te = df_te.groupby("engine_id")["cycle"].transform("max")
        rul_map = {eid: float(rul_gt[i]) for i, eid in enumerate(sorted(df_te["engine_id"].unique()))}
        df_te["rul"] = (df_te["engine_id"].map(rul_map) + (max_te - df_te["cycle"])).astype(np.float32)

        # Split ONLY training engines into train (fit) and calibration (engine-level conformal)
        eng_splits = split_engines(df_tr["engine_id"].tolist(), seed=seed)
        fit_eids = sorted(eng_splits["train"] + eng_splits["validation"])
        cal_eids = sorted(eng_splits["calibration"] + eng_splits["test"])

        scaler = StandardScaler().fit(df_tr[df_tr["engine_id"].isin(fit_eids)][feat_cols].to_numpy(np.float32))
        df_tr_s = df_tr.copy()
        df_tr_s[feat_cols] = scaler.transform(df_tr[feat_cols].to_numpy(np.float32))
        df_te_s = df_te.copy()
        df_te_s[feat_cols] = scaler.transform(df_te[feat_cols].to_numpy(np.float32))

        X_tr, y_tr_raw, _, _ = build_causal_windows(df_tr_s[df_tr_s["engine_id"].isin(fit_eids)], feat_cols, window=20)
        X_ca, y_ca, e_ca, _ = build_causal_windows(df_tr_s[df_tr_s["engine_id"].isin(cal_eids)], feat_cols, window=20)
        X_te, y_te, e_te, c_te = build_causal_windows(df_te_s, feat_cols, window=20)

        # Optional train target cap=125 documented; evaluation is ALWAYS uncapped!
        y_tr_fit = np.minimum(y_tr_raw, 125.0)
        models = {
            "mean_baseline": DummyRegressor(strategy="mean"),
            "median_baseline": DummyRegressor(strategy="median"),
            "ridge": Ridge(alpha=10.0),
            "hist_gbr": HistGradientBoostingRegressor(max_depth=5, max_iter=100, random_state=seed),
        }
        m_res: dict[str, Any] = {}
        for name, mdl in models.items():
            mdl.fit(X_tr, y_tr_fit)
            pred_ca = np.maximum(0.0, mdl.predict(X_ca))
            pred_te = np.maximum(0.0, mdl.predict(X_te))
            iv = calibrate_engine_conformal(y_ca, pred_ca, e_ca, alpha=0.1)

            cy_mae = float(np.mean(np.abs(pred_te - y_te)))
            cy_rmse = float(np.sqrt(np.mean((pred_te - y_te) ** 2)))

            # Official per-unit final-cycle prediction score (1 point per test engine)
            last_df = pd.DataFrame({"e": e_te, "c": c_te, "yt": y_te, "yp": pred_te}).sort_values("c").groupby("e", as_index=False).last()
            u_yt = last_df["yt"].to_numpy(dtype=np.float64)
            u_yp = last_df["yp"].to_numpy(dtype=np.float64)
            m_res[name] = {
                "train_rul_cap": 125.0,
                "uncapped_eval": True,
                "per_cycle": {"mae": cy_mae, "rmse": cy_rmse, "n_windows": int(len(y_te))},
                "unit_final": {
                    "n_engines": int(len(u_yt)),
                    "mae": float(np.mean(np.abs(u_yp - u_yt))),
                    "rmse": float(np.sqrt(np.mean((u_yp - u_yt) ** 2))),
                    "phm08_score": phm08_asymmetric_score(u_yt, u_yp),
                    "conformal_coverage": float(np.mean(np.abs(u_yp - u_yt) <= iv.half_width)),
                    "conformal_width": float(2.0 * iv.half_width),
                    "cal_engines": iv.n_cal_engines,
                },
            }

        subsets_report[subset] = {
            "n_train_engines": int(df_tr["engine_id"].nunique()),
            "n_fit_engines": len(fit_eids),
            "n_cal_engines": len(cal_eids),
            "n_test_engines": n_test_engines,
            "train_sha256": sha256_file(tr_path),
            "test_sha256": sha256_file(te_path),
            "rul_sha256": sha256_file(rul_path),
            "models": m_res,
        }

    summary = {
        "dataset_id": "nasa_cmapss",
        "acquisition_type": "simulated_trajectory",
        "provenance_note": (
            "Fetched from public mirror (hankroark/Turbofan-Engine-Degradation) matching Saxena et al. (2008) "
            "FD001-FD004 schemas; official data.nasa.gov timed out from this host. Cross-verify SHA-256 against "
            "official archive when reachable. Simulated data — NEVER call field validation."
        ),
        "seed": seed,
        "subsets": subsets_report,
    }
    out_path = output_dir / "cmapss_summary.json"
    out_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    summary["summary_sha256"] = sha256_file(out_path)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task", choices=["cmapss", "v12_aug"], required=True)
    args = parser.parse_args()
    if args.task == "cmapss":
        res = run_official_cmapss_suite(
            Path("data/raw/nasa_cmapss/extracted"),
            Path("artifacts/runs/stage4_cmapss"),
        )
        for sub, sd in res["subsets"].items():
            hg = sd["models"]["hist_gbr"]["unit_final"]
            rg = sd["models"]["ridge"]["unit_final"]
            print(
                f"{sub} (n_test={sd['n_test_engines']}): "
                f"Ridge RMSE={rg['rmse']:.2f} PHM08={rg['phm08_score']:.1f} cov={rg['conformal_coverage']:.2f} | "
                f"HGBR RMSE={hg['rmse']:.2f} PHM08={hg['phm08_score']:.1f} cov={hg['conformal_coverage']:.2f}"
            )
    else:
        s = run_v12_augmented_fusion(
            Path("data/raw/uci_hydraulic_447/extracted"),
            Path("artifacts/runs/stage1_uci447_seed42/split_manifest.json"),
            Path("artifacts/runs/matrix_uci447_v12_aug"),
            seeds=(17, 42, 88),
            epochs=12,
        )
        print("Protocol:", s["protocol_id"])
        for cond in ("clean", "missing_6ch", "noise_0_5", "bias_drift_1_0", "compound_sev_0_8", "all_missing"):
            print(f"  {cond}:")
            for m in ("concat", "mask_only", "quality_gated"):
                d = s["aggregated"][m][cond]
                print(f"    {m:15s}: F1={d['f1_mean']:.3f}+/-{d['f1_std']:.3f} AURC={d['aurc_mean']:.3f}+/-{d['aurc_std']:.3f} cov={d['cov_mean']:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
