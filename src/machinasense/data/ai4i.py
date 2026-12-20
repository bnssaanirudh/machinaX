"""UCI AI4I 2020 Predictive Maintenance Dataset (601) — separate SYNTHETIC tabular module (C33-C35).

Strict rules:
- NEVER fabricate temporal sequences from tabular rows.
- NEVER pool AI4I scores with measured hydraulic test-rig scores.
- Exclude UDI, Product ID, Machine failure, and TWF/HDF/PWF/OSF/RNF from model inputs!
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, f1_score, precision_score, recall_score
from sklearn.model_selection import train_test_split
from sklearn.neural_network import MLPClassifier
from sklearn.preprocessing import StandardScaler

from machinasense.data.safe_extract import safe_extract_zip
from machinasense.hashing import sha256_file

AI4I_DATASET_ID = "uci_ai4i_601"
AI4I_URL = "https://archive.ics.uci.edu/static/public/601/ai4i+2020+predictive+maintenance+dataset.zip"

AI4I_RAW_FEATURES: tuple[str, ...] = (
    "Type",
    "Air temperature [K]",
    "Process temperature [K]",
    "Rotational speed [rpm]",
    "Torque [Nm]",
    "Tool wear [min]",
)
AI4I_FORBIDDEN_INPUTS: frozenset[str] = frozenset(
    {
        "UDI",
        "Product ID",
        "Machine failure",
        "TWF",
        "HDF",
        "PWF",
        "OSF",
        "RNF",
    }
)
AI4I_FAILURE_MODES: tuple[str, ...] = ("TWF", "HDF", "PWF", "OSF", "RNF")


def download_ai4i_dataset(raw_dir: Path, *, timeout_s: float = 60.0) -> Path:
    dest = raw_dir / AI4I_DATASET_ID
    dest.mkdir(parents=True, exist_ok=True)
    csv_existing = list(dest.rglob("ai4i2020.csv"))
    if csv_existing:
        return csv_existing[0]
    zip_path = dest / "ai4i2020.zip"
    if not zip_path.is_file():
        with httpx.stream("GET", AI4I_URL, follow_redirects=True, timeout=timeout_s) as resp:
            resp.raise_for_status()
            tmp = zip_path.with_suffix(".zip.part")
            with tmp.open("wb") as fh:
                for chunk in resp.iter_bytes(65536):
                    fh.write(chunk)
            tmp.replace(zip_path)
    safe_extract_zip(zip_path, dest / "extracted")
    found = list((dest / "extracted").rglob("*.csv"))
    if not found:
        raise FileNotFoundError(f"No CSV found after extracting {zip_path}")
    return found[0]


def build_ai4i_fixture(out_dir: Path, *, n_rows: int = 300, seed: int = 42) -> Path:
    """Create a small deterministic synthetic AI4I-schema fixture for CI/smoke tests."""
    rng = np.random.default_rng(seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    types = rng.choice(["L", "M", "H"], size=n_rows, p=[0.6, 0.3, 0.1])
    air_t = rng.normal(300.0, 2.0, size=n_rows)
    proc_t = air_t + 10.0 + rng.normal(0.0, 0.8, size=n_rows)
    rpm = np.clip(rng.normal(1540.0, 180.0, size=n_rows), 1168.0, 2886.0)
    torque = np.clip(rng.normal(40.0, 10.0, size=n_rows), 3.8, 76.6)
    wear = rng.uniform(0.0, 250.0, size=n_rows)

    twf = (wear > 220.0).astype(int)
    hdf = ((proc_t - air_t < 9.0) & (rpm < 1420.0)).astype(int)
    pwf = ((rpm * torque > 90000.0) | (rpm * torque < 30000.0)).astype(int)
    osf = (wear * torque > 11000.0).astype(int)
    rnf = (rng.random(n_rows) < 0.005).astype(int)
    fail = ((twf | hdf | pwf | osf | rnf) > 0).astype(int)

    df = pd.DataFrame(
        {
            "UDI": np.arange(1, n_rows + 1),
            "Product ID": [f"{t}{i:05d}" for i, t in enumerate(types, start=1)],
            "Type": types,
            "Air temperature [K]": np.round(air_t, 1),
            "Process temperature [K]": np.round(proc_t, 1),
            "Rotational speed [rpm]": np.round(rpm).astype(int),
            "Torque [Nm]": np.round(torque, 1),
            "Tool wear [min]": np.round(wear).astype(int),
            "Machine failure": fail,
            "TWF": twf,
            "HDF": hdf,
            "PWF": pwf,
            "OSF": osf,
            "RNF": rnf,
        }
    )
    csv_path = out_dir / "ai4i2020_fixture.csv"
    df.to_csv(csv_path, index=False)
    (out_dir / "manifest.json").write_text(
        json.dumps(
            {
                "dataset_id": "fixture_ai4i",
                "acquisition_type": "synthetic_fixture",
                "csv_sha256": sha256_file(csv_path),
                "n_rows": n_rows,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return csv_path


def prepare_ai4i_features(df: pd.DataFrame, feature_cols: list[str] | None = None) -> tuple[pd.DataFrame, pd.Series]:
    """Extract leakage-free tabular features and binary ``Machine failure`` target."""
    if feature_cols is None:
        feature_cols = list(AI4I_RAW_FEATURES)
    leak = set(feature_cols).intersection(AI4I_FORBIDDEN_INPUTS)
    if leak:
        raise ValueError(f"AI4I target/ID leakage detected in features: {sorted(leak)}")
    X = df[feature_cols].copy()
    if "Type" in X.columns:
        X["Type"] = X["Type"].map({"L": 0.0, "M": 1.0, "H": 2.0})
        if X["Type"].isna().any():
            raise ValueError("Unexpected AI4I Type value outside {L, M, H}")
    y = df["Machine failure"].astype(int)
    return X.astype(np.float32), y


def run_ai4i_baselines(
    csv_path: Path,
    *,
    seed: int = 42,
    acquisition_type: str = "synthetic_dataset",
) -> dict[str, Any]:
    """Train/eval separate synthetic AI4I tabular baselines (calibrated LR, RF, HGB, small MLP)."""
    df = pd.read_csv(csv_path)
    X_df, y_s = prepare_ai4i_features(df)
    X = X_df.to_numpy()
    y = y_s.to_numpy()

    strat = y if (np.sum(y == 1) >= 4 and np.sum(y == 0) >= 4) else None
    X_tr, X_tmp, y_tr, y_tmp = train_test_split(X, y, test_size=0.40, random_state=seed, stratify=strat)
    strat2 = y_tmp if (np.sum(y_tmp == 1) >= 2 and np.sum(y_tmp == 0) >= 2) else None
    X_cal, X_te, y_cal, y_te = train_test_split(X_tmp, y_tmp, test_size=0.50, random_state=seed, stratify=strat2)

    scaler = StandardScaler().fit(X_tr)
    X_tr_s, X_cal_s, X_te_s = scaler.transform(X_tr), scaler.transform(X_cal), scaler.transform(X_te)

    # Calibrated logistic regression fitted strictly on train; calibrated on cal via prefit? Use cv=3 on train or separate cal.
    base_lr = LogisticRegression(max_iter=1000, class_weight="balanced", random_state=seed)
    models: dict[str, Any] = {
        "calibrated_logistic": CalibratedClassifierCV(base_lr, method="sigmoid", cv=3),
        "random_forest": RandomForestClassifier(
            n_estimators=120, class_weight="balanced_subsample", random_state=seed, n_jobs=1
        ),
        "gradient_boosting": HistGradientBoostingClassifier(
            max_depth=4, max_iter=100, class_weight="balanced", random_state=seed
        ),
        "small_mlp": MLPClassifier(
            hidden_layer_sizes=(32, 16), max_iter=300, early_stopping=True, random_state=seed
        ),
    }

    results: dict[str, Any] = {}
    for name, mdl in models.items():
        mdl.fit(X_tr_s, y_tr)
        # Pick operating threshold on calibration split to maximize F1 (never test!)
        cal_p = mdl.predict_proba(X_cal_s)[:, 1]
        best_thr, best_f1 = 0.5, -1.0
        for thr in np.linspace(0.1, 0.9, 17):
            f1_c = float(f1_score(y_cal, (cal_p >= thr).astype(int), zero_division=0))
            if f1_c > best_f1:
                best_f1 = f1_c
                best_thr = float(thr)

        te_p = mdl.predict_proba(X_te_s)[:, 1]
        te_pred = (te_p >= best_thr).astype(int)
        pos_sup = int(y_te.sum())
        neg_sup = int(len(y_te) - pos_sup)
        fp = int(np.sum((te_pred == 1) & (y_te == 0)))
        results[name] = {
            "cal_threshold": best_thr,
            "test_support": {"positive": pos_sup, "negative": neg_sup, "total": int(len(y_te))},
            "pr_auc": float(average_precision_score(y_te, te_p)) if (pos_sup > 0 and neg_sup > 0) else None,
            "precision": float(precision_score(y_te, te_pred, zero_division=0)),
            "recall": float(recall_score(y_te, te_pred, zero_division=0)),
            "f1": float(f1_score(y_te, te_pred, zero_division=0)),
            "false_alarms": fp,
            "false_alarm_rate": float(fp / max(1, neg_sup)),
        }

    # Tuned class-balanced MLP (PyTorch BCEWithLogitsLoss with train-only pos_weight)
    import torch
    import torch.nn as nn

    torch.manual_seed(seed)
    pos_tr = float(max(1, int(y_tr.sum())))
    neg_tr = float(max(1, int(len(y_tr) - y_tr.sum())))
    pos_weight = torch.tensor([neg_tr / pos_tr], dtype=torch.float32)

    class _BalancedMLP(nn.Module):
        def __init__(self, d_in: int) -> None:
            super().__init__()
            self.net = nn.Sequential(
                nn.Linear(d_in, 48),
                nn.LayerNorm(48),
                nn.GELU(),
                nn.Dropout(0.15),
                nn.Linear(48, 24),
                nn.GELU(),
                nn.Linear(24, 1),
            )

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            return self.net(x).squeeze(-1)

    t_mlp = _BalancedMLP(X_tr_s.shape[1])
    opt = torch.optim.AdamW(t_mlp.parameters(), lr=3e-3, weight_decay=1e-3)
    loss_fn = nn.BCEWithLogitsLoss(pos_weight=pos_weight)
    xt = torch.from_numpy(X_tr_s.astype(np.float32))
    yt = torch.from_numpy(y_tr.astype(np.float32))
    xc = torch.from_numpy(X_cal_s.astype(np.float32))
    xte = torch.from_numpy(X_te_s.astype(np.float32))
    rng_m = np.random.default_rng(seed)
    best_ap = -1.0
    best_st = {k: v.detach().clone() for k, v in t_mlp.state_dict().items()}
    for _ in range(35):
        t_mlp.train()
        order = rng_m.permutation(len(y_tr))
        for s in range(0, len(y_tr), 128):
            idx = order[s : s + 128]
            opt.zero_grad(set_to_none=True)
            loss = loss_fn(t_mlp(xt[idx]), yt[idx])
            loss.backward()
            opt.step()
        t_mlp.eval()
        with torch.no_grad():
            cp = torch.sigmoid(t_mlp(xc)).numpy()
        if np.sum(y_cal == 1) > 0 and np.sum(y_cal == 0) > 0:
            ap = float(average_precision_score(y_cal, cp))
            if ap > best_ap:
                best_ap = ap
                best_st = {k: v.detach().clone() for k, v in t_mlp.state_dict().items()}
    t_mlp.load_state_dict(best_st)
    t_mlp.eval()
    with torch.no_grad():
        cal_p_t = torch.sigmoid(t_mlp(xc)).numpy()
        te_p_t = torch.sigmoid(t_mlp(xte)).numpy()
    best_thr_t, best_f1_t = 0.5, -1.0
    for thr in np.linspace(0.1, 0.95, 35):
        f1_c = float(f1_score(y_cal, (cal_p_t >= thr).astype(int), zero_division=0))
        if f1_c > best_f1_t:
            best_f1_t = f1_c
            best_thr_t = float(thr)
    te_pred_t = (te_p_t >= best_thr_t).astype(int)
    pos_sup = int(y_te.sum())
    neg_sup = int(len(y_te) - pos_sup)
    fp_t = int(np.sum((te_pred_t == 1) & (y_te == 0)))
    results["balanced_pytorch_mlp"] = {
        "cal_threshold": best_thr_t,
        "pos_weight_train": float(neg_tr / pos_tr),
        "test_support": {"positive": pos_sup, "negative": neg_sup, "total": int(len(y_te))},
        "pr_auc": float(average_precision_score(y_te, te_p_t)) if (pos_sup > 0 and neg_sup > 0) else None,
        "precision": float(precision_score(y_te, te_pred_t, zero_division=0)),
        "recall": float(recall_score(y_te, te_pred_t, zero_division=0)),
        "f1": float(f1_score(y_te, te_pred_t, zero_division=0)),
        "false_alarms": fp_t,
        "false_alarm_rate": float(fp_t / max(1, neg_sup)),
    }

    return {
        "dataset_id": AI4I_DATASET_ID if acquisition_type == "synthetic_dataset" else "fixture_ai4i",
        "acquisition_type": acquisition_type,
        "csv_sha256": sha256_file(csv_path),
        "n_rows": int(len(df)),
        "feature_columns": list(AI4I_RAW_FEATURES),
        "excluded_leakage_columns": sorted(AI4I_FORBIDDEN_INPUTS),
        "seed": seed,
        "models": results,
        "disclaimer": (
            "AI4I 2020 is a SYNTHETIC tabular dataset. Do NOT present as measured industrial data, "
            "do NOT fabricate sequences, and do NOT pool metrics with UCI Hydraulic 447."
        ),
    }
