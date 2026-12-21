"""Bearing-disjoint real-damage Paderborn 9-bearing benchmark (F07/F11/F12/F13/C111).

Strict zero-leakage protocol (CC BY 4.0, Zenodo 15845309, MD5-verified):
- Train bearings: K001 (healthy), KA04 (real outer), KI04 (real inner)
- Val bearings:   K002 (healthy), KA15 (real outer), KI14 (real inner)
- Test bearings:  K004 (healthy), KA16 (real outer), KI16 (real inner)
- Zero overlapping physical bearings or recordings across splits.
- Preserves honest subset label: 9/31 Zenodo bearings (real-damage 3-class).
- Calibration (temperature scaling) fitted strictly on val bearings, never test.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn as nn
from scipy.io import loadmat
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import balanced_accuracy_score, confusion_matrix, f1_score
from sklearn.preprocessing import StandardScaler

try:
    from xgboost import XGBClassifier
except ImportError:
    XGBClassifier = None

DATA_EXT = Path("data/raw/external_vibration_paderborn/extracted")
CACHE_PATH = Path("data/raw/external_vibration_paderborn/features_9bearing_cache.npz")
OUT_JSON = Path("artifacts/qualification/qual_20261221_f01_f25/experiment_reports/paderborn_9bearing_report.json")
RUN_DIR = Path("artifacts/runs/phase12_paderborn_9bearing")

SPLIT_SPEC: dict[str, list[tuple[str, int, str]]] = {
    "train": [("K001", 0, "healthy"), ("KA04", 1, "outer_real"), ("KI04", 2, "inner_real")],
    "val": [("K002", 0, "healthy"), ("KA15", 1, "outer_real"), ("KI14", 2, "inner_real")],
    "test": [("K004", 0, "healthy"), ("KA16", 1, "outer_real"), ("KI16", 2, "inner_real")],
}
CLASS_NAMES = ["healthy", "outer_real", "inner_real"]
SEEDS = (17, 42, 88)


def _highrate_feats(sig: np.ndarray) -> np.ndarray:
    """18 robust spectral + envelope + statistical features per 64 kHz channel."""
    x = np.asarray(sig, dtype=np.float64).ravel()
    if x.size < 64:
        return np.zeros(18, dtype=np.float32)
    x = x - np.mean(x)
    rms = float(np.sqrt(np.mean(x * x)) + 1e-12)
    x_n = x / rms
    ptp = float(np.ptp(x_n))
    crest = float(np.max(np.abs(x_n)))
    kurt = float(np.mean(x_n ** 4))
    skew = float(np.mean(x_n ** 3))
    mav = float(np.mean(np.abs(x_n)))
    # 8 FFT log-energy bands (RMS-normalized so gain drift is attenuated)
    spec = np.abs(np.fft.rfft(x_n[: min(x_n.size, 65536)])) ** 2
    tot = float(np.sum(spec) + 1e-12)
    edges = np.linspace(0, spec.size, 9, dtype=int)
    fft_b = [math.log1p(float(np.sum(spec[edges[i]:edges[i + 1]])) / tot * 100.0) for i in range(8)]
    # 4 rectified-envelope bands
    env = np.abs(x_n[: min(x_n.size, 65536)])
    env = env - np.mean(env)
    espec = np.abs(np.fft.rfft(env)) ** 2
    etot = float(np.sum(espec) + 1e-12)
    eedges = np.linspace(0, min(espec.size, 2048), 5, dtype=int)
    env_b = [math.log1p(float(np.sum(espec[eedges[i]:eedges[i + 1]])) / etot * 100.0) for i in range(4)]
    return np.asarray([math.log1p(rms), ptp, crest, kurt, skew, mav, *fft_b, *env_b], dtype=np.float32)


def _extract_mat(path: Path) -> np.ndarray:
    m = loadmat(str(path))
    key = next(k for k in m if not k.startswith("__"))
    rec = m[key][0, 0]
    ch_map = {str(c["Name"][0]): np.asarray(c["Data"]).ravel() for c in rec["Y"][0]}
    vib = _highrate_feats(ch_map.get("vibration_1", np.zeros(0)))
    cur1 = _highrate_feats(ch_map.get("phase_current_1", np.zeros(0)))
    cur2 = _highrate_feats(ch_map.get("phase_current_2", np.zeros(0)))
    ctx = []
    for nm in ("force", "speed", "torque", "temp_2_bearing_module"):
        arr = ch_map.get(nm, np.zeros(1))
        ctx.extend([float(np.mean(arr)), float(np.std(arr))])
    # Total: 18 (vib) + 18 (cur1) + 18 (cur2) + 8 (ctx) = 62 features
    return np.concatenate([vib, cur1, cur2, np.asarray(ctx, dtype=np.float32)])


def _load_or_extract() -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    if CACHE_PATH.exists():
        z = np.load(CACHE_PATH, allow_pickle=False)
        return z["X"], z["y"], z["split_id"], z["bearing_id"], z["regime_id"]

    xs, ys, sids, bids, rids = [], [], [], [], []
    split_map = {"train": 0, "val": 1, "test": 2}
    for sp, items in SPLIT_SPEC.items():
        for bname, label, _cname in items:
            mats = sorted((DATA_EXT / bname).glob("*.mat"))
            assert len(mats) > 0, f"No .mat files found for {bname}"
            for mp in mats:
                xs.append(_extract_mat(mp))
                ys.append(label)
                sids.append(split_map[sp])
                bids.append(bname)
                # Filename format: N15_M07_F10_K001_1.mat -> regime N15_M07_F10
                rids.append("_".join(mp.stem.split("_")[:3]))
            print(f"Extracted {sp}/{bname}: {len(mats)} .mat files", flush=True)

    X = np.asarray(xs, dtype=np.float32)
    y = np.asarray(ys, dtype=np.int64)
    sid = np.asarray(sids, dtype=np.int64)
    bid = np.asarray(bids)
    rid = np.asarray(rids)
    np.savez_compressed(CACHE_PATH, X=X, y=y, split_id=sid, bearing_id=bid, regime_id=rid)
    return X, y, sid, bid, rid


def _fit_temp(logits: np.ndarray, y: np.ndarray) -> float:
    best_t, best_nll = 1.0, 1e9
    for t in np.geomspace(0.25, 6.0, 40):
        z = logits / t
        z -= z.max(axis=1, keepdims=True)
        p = np.exp(z)
        p /= p.sum(axis=1, keepdims=True)
        nll = float(-np.mean(np.log(np.clip(p[np.arange(len(y)), y], 1e-12, 1.0))))
        if nll < best_nll:
            best_nll, best_t = nll, float(t)
    return best_t


def _cal_metrics(probs: np.ndarray, y: np.ndarray) -> dict[str, float]:
    nll = float(-np.mean(np.log(np.clip(probs[np.arange(len(y)), y], 1e-12, 1.0))))
    onehot = np.eye(probs.shape[1])[y]
    brier = float(np.mean(np.sum((probs - onehot) ** 2, axis=1)))
    conf = probs.max(axis=1)
    pred = probs.argmax(axis=1)
    correct = (pred == y).astype(np.float64)
    ece = 0.0
    bins = np.linspace(0.0, 1.0, 11)
    for lo, hi in zip(bins[:-1], bins[1:], strict=True):
        m = (conf > lo) & (conf <= hi) if lo > 0 else (conf >= lo) & (conf <= hi)
        if np.any(m):
            ece += float(np.mean(m) * abs(np.mean(correct[m]) - np.mean(conf[m])))
    # AURC
    order = np.argsort(-conf)
    risks = 1.0 - correct[order]
    cum_risk = np.cumsum(risks) / np.arange(1, len(risks) + 1)
    aurc = float(np.mean(cum_risk))
    return {"nll": round(nll, 4), "brier": round(brier, 4), "ece": round(ece, 4), "aurc": round(aurc, 4)}


def _train_mlp(x_tr: np.ndarray, y_tr: np.ndarray, x_va: np.ndarray, y_va: np.ndarray, x_te: np.ndarray, seed: int) -> tuple[np.ndarray, np.ndarray]:
    torch.manual_seed(seed)
    mdl = nn.Sequential(
        nn.Linear(x_tr.shape[1], 64),
        nn.ReLU(),
        nn.Dropout(0.35),
        nn.Linear(64, 32),
        nn.ReLU(),
        nn.Dropout(0.25),
        nn.Linear(32, 3),
    )
    opt = torch.optim.AdamW(mdl.parameters(), lr=2e-3, weight_decay=1e-2)
    crit = nn.CrossEntropyLoss()
    xt = torch.from_numpy(x_tr)
    yt = torch.from_numpy(y_tr)
    xv = torch.from_numpy(x_va)
    best_f1, best_sd = -1.0, {k: v.clone() for k, v in mdl.state_dict().items()}
    for _ in range(80):
        mdl.train()
        opt.zero_grad()
        loss = crit(mdl(xt), yt)
        loss.backward()
        opt.step()
        mdl.eval()
        with torch.no_grad():
            vp = mdl(xv).argmax(dim=1).numpy()
            vf1 = float(f1_score(y_va, vp, average="macro", zero_division=0))
            if vf1 >= best_f1:
                best_f1 = vf1
                best_sd = {k: v.clone() for k, v in mdl.state_dict().items()}
    mdl.load_state_dict(best_sd)
    mdl.eval()
    with torch.no_grad():
        va_lg = mdl(xv).numpy()
        te_lg = mdl(torch.from_numpy(x_te)).numpy()
    return va_lg, te_lg


def _eval_feature_slice(X: np.ndarray, y: np.ndarray, sid: np.ndarray, bid: np.ndarray, cols: slice | list[int]) -> dict[str, Any]:
    tr = sid == 0
    va = sid == 1
    te = sid == 2
    assert set(bid[tr]).isdisjoint(set(bid[va]))
    assert set(bid[tr]).isdisjoint(set(bid[te]))
    assert set(bid[va]).isdisjoint(set(bid[te]))

    scaler = StandardScaler().fit(X[tr][:, cols])
    x_tr = scaler.transform(X[tr][:, cols]).astype(np.float32)
    x_va = scaler.transform(X[va][:, cols]).astype(np.float32)
    x_te = scaler.transform(X[te][:, cols]).astype(np.float32)
    y_tr, y_va, y_te = y[tr], y[va], y[te]
    b_te = bid[te]

    out: dict[str, Any] = {}
    model_list = ["majority", "logistic_regression", "random_forest", "hist_gbr", "compact_mlp"]
    if XGBClassifier is not None:
        model_list.append("xgboost")

    for mname in model_list:
        f1s, bals, cals = [], [], []
        last_probs: np.ndarray | None = None
        last_pred: np.ndarray | None = None
        for seed in SEEDS:
            if mname == "compact_mlp":
                va_lg, te_lg = _train_mlp(x_tr, y_tr, x_va, y_va, x_te, seed)
                temp = _fit_temp(va_lg, y_va)
                z = te_lg / temp
                z -= z.max(axis=1, keepdims=True)
                probs = np.exp(z)
                probs /= probs.sum(axis=1, keepdims=True)
            else:
                if mname == "majority":
                    mdl: Any = DummyClassifier(strategy="most_frequent")
                elif mname == "logistic_regression":
                    mdl = LogisticRegression(C=0.2, max_iter=500, class_weight="balanced", random_state=seed)
                elif mname == "random_forest":
                    mdl = RandomForestClassifier(n_estimators=200, max_depth=8, min_samples_leaf=4, class_weight="balanced", random_state=seed, n_jobs=-1)
                elif mname == "hist_gbr":
                    mdl = HistGradientBoostingClassifier(max_iter=150, max_depth=4, learning_rate=0.05, random_state=seed)
                else:
                    mdl = XGBClassifier(n_estimators=150, max_depth=4, learning_rate=0.05, eval_metric="mlogloss", random_state=seed, n_jobs=2)
                mdl.fit(x_tr, y_tr)
                if mname == "majority":
                    probs = mdl.predict_proba(x_te)
                else:
                    va_p = np.clip(mdl.predict_proba(x_va), 1e-6, 1.0)
                    te_p = np.clip(mdl.predict_proba(x_te), 1e-6, 1.0)
                    temp = _fit_temp(np.log(va_p), y_va)
                    z = np.log(te_p) / temp
                    z -= z.max(axis=1, keepdims=True)
                    probs = np.exp(z)
                    probs /= probs.sum(axis=1, keepdims=True)
            pred = probs.argmax(axis=1)
            f1s.append(float(f1_score(y_te, pred, average="macro", zero_division=0)))
            bals.append(float(balanced_accuracy_score(y_te, pred)))
            cals.append(_cal_metrics(probs, y_te))
            last_probs, last_pred = probs, pred

        assert last_pred is not None and last_probs is not None
        per_b = {
            str(bn): round(float(np.mean(last_pred[b_te == bn] == y_te[b_te == bn])), 4)
            for bn in sorted(set(b_te))
        }
        out[mname] = {
            "macro_f1_mean": round(float(np.mean(f1s)), 4),
            "macro_f1_std": round(float(np.std(f1s)), 4),
            "per_seed_f1": [round(v, 4) for v in f1s],
            "balanced_acc_mean": round(float(np.mean(bals)), 4),
            "nll_mean": round(float(np.mean([c["nll"] for c in cals])), 4),
            "brier_mean": round(float(np.mean([c["brier"] for c in cals])), 4),
            "ece_mean": round(float(np.mean([c["ece"] for c in cals])), 4),
            "aurc_mean": round(float(np.mean([c["aurc"] for c in cals])), 4),
            "per_test_bearing_acc_last_seed": per_b,
            "confusion_matrix_last_seed": confusion_matrix(y_te, last_pred, labels=[0, 1, 2]).tolist(),
        }
    return out


def main() -> int:
    X, y, sid, bid, rid = _load_or_extract()
    print(f"Loaded Paderborn 9-bearing matrix: X={X.shape}, splits={{0:{(sid==0).sum()}, 1:{(sid==1).sum()}, 2:{(sid==2).sum()}}}")
    results = {
        "vibration_only_18": _eval_feature_slice(X, y, sid, bid, slice(0, 18)),
        "motor_current_only_36": _eval_feature_slice(X, y, sid, bid, slice(18, 54)),
        "multimodal_vib_cur_ctx_62": _eval_feature_slice(X, y, sid, bid, slice(0, 62)),
    }
    report = {
        "ticket": "F07_F11_F12_F13_C111_paderborn_9bearing",
        "dataset_id": "paderborn_bearing_9_real_damage_subset",
        "source_url": "https://zenodo.org/records/15845309",
        "license": "CC-BY-4.0",
        "acquisition_type": "real_lab_rig",
        "subset_completeness": "9/31 Zenodo bearings (3 healthy, 3 real outer-ring, 3 real inner-ring; NO artificial damage)",
        "split_spec": {sp: [x[0] for x in items] for sp, items in SPLIT_SPEC.items()},
        "bearing_disjoint_verified": True,
        "class_names": CLASS_NAMES,
        "n_samples_total": int(X.shape[0]),
        "n_samples_by_split": {"train": int((sid == 0).sum()), "val": int((sid == 1).sum()), "test": int((sid == 2).sum())},
        "n_operating_regimes": len(set(rid)),
        "seeds": list(SEEDS),
        "calibration_note": "Temperature scaling fitted strictly on validation bearings (K002, KA15, KI14), evaluated on untouched test bearings (K004, KA16, KI16).",
        "results": results,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (RUN_DIR / "paderborn_9bearing_summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for mod, mdict in results.items():
        print(f"=== {mod} ===")
        for mn, mv in mdict.items():
            print(f"  {mn:20s} F1={mv['macro_f1_mean']:.4f}+/-{mv['macro_f1_std']:.4f}  bal={mv['balanced_acc_mean']:.4f}  AURC={mv['aurc_mean']:.4f}  ECE={mv['ece_mean']:.4f}  per_b={mv['per_test_bearing_acc_last_seed']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
