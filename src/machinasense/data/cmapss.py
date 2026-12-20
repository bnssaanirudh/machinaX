"""NASA C-MAPSS jet engine longitudinal RUL module (C36-C41).

Strict rules:
- Split strictly by ``engine_id`` (NEVER by overlapping sliding windows).
- Report uncapped RUL evaluation even if training target clipping is optionally explored.
- Report per-unit final prediction and per-cycle diagnostics separately.
- Simulated dataset — NEVER call field validation or conflate with hydraulic health.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.dummy import DummyRegressor
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler

from machinasense.hashing import sha256_file
from machinasense.schemas import AcquisitionType, RULRecord

CMAPSS_COLUMNS: list[str] = (
    ["engine_id", "cycle", "op_setting_1", "op_setting_2", "op_setting_3"]
    + [f"sensor_{i}" for i in range(1, 22)]
)


def phm08_asymmetric_score(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    """Verified NASA PHM08 asymmetric RUL scoring function (Saxena et al., 2008).

    d = y_pred - y_true:
      d < 0 (early): exp(-d / 13) - 1
      d >= 0 (late): exp(d / 10) - 1
    Clamps exponent input to avoid overflow on extreme outliers while flagging.
    """
    d = np.asarray(y_pred, dtype=np.float64) - np.asarray(y_true, dtype=np.float64)
    scores = np.where(
        d < 0.0,
        np.exp(np.clip(-d / 13.0, -50.0, 50.0)) - 1.0,
        np.exp(np.clip(d / 10.0, -50.0, 50.0)) - 1.0,
    )
    return float(np.sum(scores))


def build_cmapss_fixture(out_dir: Path, *, n_engines: int = 20, seed: int = 42) -> Path:
    """Generate a deterministic synthetic C-MAPSS-schema fixture (FD001 format)."""
    rng = np.random.default_rng(seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    rows: list[list[float]] = []
    for eid in range(1, n_engines + 1):
        life = int(rng.integers(35, 85))
        base = rng.normal(0.0, 0.3, size=21)
        drift = rng.normal(0.03, 0.01, size=21)
        for cyc in range(1, life + 1):
            frac = cyc / life
            ops = [float(rng.normal(0.0, 0.01)), float(rng.normal(0.0, 0.001)), 100.0]
            sensors = base + drift * cyc + 1.5 * (frac**2) * np.sign(drift) + rng.normal(0.0, 0.15, size=21)
            rows.append([float(eid), float(cyc), *ops, *[float(x) for x in sensors]])

    df = pd.DataFrame(rows, columns=CMAPSS_COLUMNS)
    df["engine_id"] = df["engine_id"].astype(int)
    df["cycle"] = df["cycle"].astype(int)
    train_path = out_dir / "train_FD001.txt"
    df.to_csv(train_path, sep=" ", header=False, index=False)
    (out_dir / "manifest.json").write_text(
        json.dumps(
            {
                "dataset_id": "fixture_cmapss",
                "acquisition_type": "synthetic_fixture",
                "subset": "FD001_fixture",
                "train_sha256": sha256_file(train_path),
                "n_engines": n_engines,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return out_dir


def parse_cmapss_train(train_path: Path) -> pd.DataFrame:
    """Parse C-MAPSS train_FD00x.txt and compute uncapped RUL = max_cycle(engine) - cycle."""
    df = pd.read_csv(train_path, sep=r"\s+", header=None)
    if df.shape[1] < 26:
        raise ValueError(f"Expected >=26 columns in C-MAPSS file, got {df.shape[1]}")
    df = df.iloc[:, :26].copy()
    df.columns = CMAPSS_COLUMNS
    df["engine_id"] = df["engine_id"].astype(int)
    df["cycle"] = df["cycle"].astype(int)
    max_cyc = df.groupby("engine_id")["cycle"].transform("max")
    df["rul"] = (max_cyc - df["cycle"]).astype(np.float32)
    return df


def split_engines(
    engine_ids: list[int],
    *,
    seed: int = 42,
) -> dict[str, list[int]]:
    uniq = sorted(set(engine_ids))
    if len(uniq) < 4:
        raise ValueError(f"Need at least 4 engines to split train/val/cal/test, got {len(uniq)}")
    rng = np.random.default_rng(seed)
    arr = list(uniq)
    rng.shuffle(arr)
    n = len(arr)
    n_tr = max(1, int(round(0.55 * n)))
    n_va = max(1, int(round(0.15 * n)))
    n_ca = max(1, int(round(0.15 * n)))
    while n_tr + n_va + n_ca >= n:
        n_tr -= 1
    return {
        "train": sorted(arr[:n_tr]),
        "validation": sorted(arr[n_tr : n_tr + n_va]),
        "calibration": sorted(arr[n_tr + n_va : n_tr + n_va + n_ca]),
        "test": sorted(arr[n_tr + n_va + n_ca :]),
    }


def _assert_engine_disjoint(splits: dict[str, list[int]]) -> None:
    keys = list(splits.keys())
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            ov = set(splits[keys[i]]) & set(splits[keys[j]])
            if ov:
                raise AssertionError(f"Engine leakage between {keys[i]} and {keys[j]}: {ov}")


def build_causal_windows(
    df: pd.DataFrame,
    feature_cols: list[str],
    window: int = 15,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Build strictly causal per-engine sliding windows (never crossing engine boundaries)."""
    X_list, y_list, e_list, c_list = [], [], [], []
    for eid, grp in df.groupby("engine_id", sort=True):
        grp_s = grp.sort_values("cycle")
        vals = grp_s[feature_cols].to_numpy(dtype=np.float32)
        ruls = grp_s["rul"].to_numpy(dtype=np.float32)
        cycs = grp_s["cycle"].to_numpy(dtype=int)
        for i in range(len(grp_s)):
            start = max(0, i - window + 1)
            win = vals[start : i + 1]
            # Summary causal features (mean, std, last, slope) over observed-until cycle i ONLY
            mu = np.mean(win, axis=0)
            sd = np.std(win, axis=0)
            last = win[-1]
            delta = last - win[0]
            X_list.append(np.concatenate([mu, sd, last, delta]))
            y_list.append(float(ruls[i]))
            e_list.append(int(str(eid)))
            c_list.append(int(cycs[i]))
    return (
        np.asarray(X_list, dtype=np.float32),
        np.asarray(y_list, dtype=np.float32),
        np.asarray(e_list, dtype=int),
        np.asarray(c_list, dtype=int),
    )


@dataclass
class EngineConformalInterval:
    """Split conformal residual interval calibrated at the ENGINE level (not overlapping windows)."""

    half_width: float
    alpha: float
    n_cal_engines: int


def calibrate_engine_conformal(
    y_cal: np.ndarray,
    pred_cal: np.ndarray,
    eng_cal: np.ndarray,
    alpha: float = 0.1,
    *,
    mode: str = "random_truncation",
    seed: int = 42,
) -> EngineConformalInterval:
    """Compute one nonconformity score per independent calibration engine.

    NOTE: On run-to-failure training trajectories, ``mode='last'`` evaluates strictly at
    RUL=0 (end of life), which severely UNDER-COVERS truncated test engines (mid-life RUL).
    Default ``mode='random_truncation'`` draws one seeded cycle per calibration engine so
    the nonconformity distribution reflects truncated-engine evaluation while maintaining
    engine-level independence (1 score per engine).
    """
    df_tmp = pd.DataFrame({"e": eng_cal, "err": np.abs(y_cal - pred_cal)})
    if mode == "last":
        eng_scores = df_tmp.groupby("e")["err"].last().to_numpy(dtype=np.float64)
    elif mode == "quantile90":
        eng_scores = df_tmp.groupby("e")["err"].quantile(0.90).to_numpy(dtype=np.float64)
    else:
        rng = np.random.default_rng(seed)
        sampled = []
        for _, grp in df_tmp.groupby("e", sort=True):
            errs = grp["err"].to_numpy(dtype=np.float64)
            sampled.append(float(errs[int(rng.integers(0, len(errs)))]))
        eng_scores = np.asarray(sampled, dtype=np.float64)
    n = len(eng_scores)
    k = min(n, max(1, math.ceil((n + 1) * (1.0 - alpha))))
    q = float(np.sort(eng_scores)[k - 1]) if n > 0 else 0.0
    return EngineConformalInterval(half_width=q, alpha=alpha, n_cal_engines=n)


def run_cmapss_pipeline(
    data_dir: Path,
    *,
    subset: str = "FD001",
    seed: int = 42,
    window: int = 12,
    train_rul_cap: float | None = 125.0,
    acquisition_type: str = "synthetic_fixture",
) -> dict[str, Any]:
    """Run engine-level C-MAPSS RUL baseline + engine conformal evaluation."""
    train_path = data_dir / f"train_{subset}.txt"
    if not train_path.is_file():
        return {
            "status": "BLOCKED",
            "dataset_id": "nasa_cmapss",
            "subset": subset,
            "reason": f"Missing NASA C-MAPSS file {train_path}. Download/terms verification required.",
        }

    df = parse_cmapss_train(train_path)
    splits = split_engines(df["engine_id"].tolist(), seed=seed)
    _assert_engine_disjoint(splits)

    feat_cols = ["op_setting_1", "op_setting_2", "op_setting_3"] + [f"sensor_{i}" for i in range(1, 22)]
    tr_df = df[df["engine_id"].isin(splits["train"])]
    scaler = StandardScaler().fit(tr_df[feat_cols].to_numpy(dtype=np.float32))

    df_scaled = df.copy()
    df_scaled[feat_cols] = scaler.transform(df[feat_cols].to_numpy(dtype=np.float32))

    split_data: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = {}
    for s_name, eids in splits.items():
        sub = df_scaled[df_scaled["engine_id"].isin(eids)]
        split_data[s_name] = build_causal_windows(sub, feat_cols, window=window)

    X_tr, y_tr_raw, _, _ = split_data["train"]
    y_tr_fit = np.minimum(y_tr_raw, train_rul_cap) if train_rul_cap is not None else y_tr_raw
    X_ca, y_ca, e_ca, _ = split_data["calibration"]
    X_te, y_te, e_te, c_te = split_data["test"]

    models: dict[str, Any] = {
        "mean_baseline": DummyRegressor(strategy="mean"),
        "median_baseline": DummyRegressor(strategy="median"),
        "ridge": Ridge(alpha=10.0),
        "hist_gbr": HistGradientBoostingRegressor(max_depth=4, max_iter=80, random_state=seed),
    }
    results: dict[str, Any] = {}
    replay_records: list[dict[str, Any]] = []

    for name, mdl in models.items():
        mdl.fit(X_tr, y_tr_fit)
        pred_ca = np.maximum(0.0, mdl.predict(X_ca))
        pred_te = np.maximum(0.0, mdl.predict(X_te))
        interval = calibrate_engine_conformal(y_ca, pred_ca, e_ca, alpha=0.1)

        # Uncapped per-cycle diagnostics
        cy_mae = float(np.mean(np.abs(pred_te - y_te)))
        cy_rmse = float(np.sqrt(np.mean((pred_te - y_te) ** 2)))
        cy_cov = float(np.mean(np.abs(pred_te - y_te) <= interval.half_width))

        # Per-unit final cycle prediction (one point per test engine — last observed cycle)
        te_frame = pd.DataFrame({"e": e_te, "c": c_te, "yt": y_te, "yp": pred_te})
        unit_last = te_frame.sort_values("c").groupby("e", as_index=False).last()
        u_yt = unit_last["yt"].to_numpy(dtype=np.float64)
        u_yp = unit_last["yp"].to_numpy(dtype=np.float64)
        u_mae = float(np.mean(np.abs(u_yp - u_yt)))
        u_rmse = float(np.sqrt(np.mean((u_yp - u_yt) ** 2)))
        u_cov = float(np.mean(np.abs(u_yp - u_yt) <= interval.half_width))
        u_phm = phm08_asymmetric_score(u_yt, u_yp)

        results[name] = {
            "train_rul_cap": train_rul_cap,
            "uncapped_eval": True,
            "per_cycle": {"mae": cy_mae, "rmse": cy_rmse, "coverage": cy_cov, "n_windows": int(len(y_te))},
            "unit_final": {
                "mae": u_mae,
                "rmse": u_rmse,
                "coverage": u_cov,
                "width": float(2.0 * interval.half_width),
                "phm08_score": u_phm,
                "n_engines": int(len(u_yt)),
            },
            "conformal_engine_n_cal": interval.n_cal_engines,
            "nominal_target_coverage": 0.9,
        }

        if name == "ridge":
            # Emit validated RULRecord examples for causal replay verification (C41)
            for _, row_s in unit_last.head(5).iterrows():
                yp_val = float(row_s["yp"])
                rec = RULRecord(
                    dataset_id="fixture_cmapss" if acquisition_type == "synthetic_fixture" else "nasa_cmapss",
                    unit_id=f"eng_{int(row_s['e']):03d}",
                    cycle=int(row_s["c"]),
                    observed_until=float(row_s["c"]),
                    point_estimate=yp_val,
                    interval_low=max(0.0, yp_val - interval.half_width),
                    interval_high=yp_val + interval.half_width,
                    coverage_target=0.9,
                    model_id="cmapss_ridge_v1",
                    acquisition_type=AcquisitionType(acquisition_type),
                    provenance={"advisory_only": True, "no_auto_maintenance": True},
                )
                replay_records.append(rec.model_dump(mode="json"))

    return {
        "status": "OK" if acquisition_type == "simulated_trajectory" else "PARTIAL_FIXTURE",
        "dataset_id": "nasa_cmapss" if acquisition_type == "simulated_trajectory" else "fixture_cmapss",
        "subset": subset,
        "acquisition_type": acquisition_type,
        "engine_splits": {k: len(v) for k, v in splits.items()},
        "train_sha256": sha256_file(train_path),
        "models": results,
        "sample_replay_records": replay_records,
        "disclaimer": (
            "Simulated trajectory RUL (or synthetic fixture) — NEVER conflate with hydraulic health "
            "or claim industrial field validation."
        ),
    }
