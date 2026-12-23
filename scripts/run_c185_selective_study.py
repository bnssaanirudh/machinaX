"""Selective classification & 5% accepted-error target study on strict UCI 447 splits (C185, C186).

Compares LogisticRegression (full 238-feature stats), XGBoost, active cnn1d_uci447@1.1.0,
and a calibrated soft-voting ensemble (LR + XGB + CNN1D) strictly on disjoint
train / val / calibration / test splits. Fits temperature scaling & thresholds ONLY on
calibration_ids — NEVER tunes on held-out test_ids. Reports exact coverage achievable at
<=5% accepted error (both joint 4-component exact AND per-component macro average) honestly.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, confusion_matrix, f1_score
from sklearn.preprocessing import StandardScaler
from xgboost import XGBClassifier

from machinasense.calibration.temperature import TemperatureCalibrator
from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_CLASS_MAP
from machinasense.serving.diagnostic_service import DiagnosticService

OUT_JSON = Path("artifacts/qualification/qual_20261223_v1/c185_selective_study.json")


def _extract_rich_features(pre: dict[str, tuple[np.ndarray, np.ndarray]], indices: list[int]) -> np.ndarray:
    """14 features per channel (mean, std, min, max, q10, q25, q50, q75, q90, rms, skew_proxy, slope, valid_frac, range) = 238."""
    n = len(indices)
    feats = np.zeros((n, len(HYDRAULIC_CHANNEL_ORDER) * 14), dtype=np.float32)
    for ri, raw_idx in enumerate(indices):
        for ci, ch in enumerate(HYDRAULIC_CHANNEL_ORDER):
            arr = pre[ch][0][raw_idx]
            msk = pre[ch][1][raw_idx]
            base = ci * 14
            vf = float(msk.mean()) if msk.size else 0.0
            feats[ri, base + 12] = vf
            if msk.any():
                vv = arr[msk]
                mu = float(vv.mean())
                sd = float(vv.std())
                q10, q25, q50, q75, q90 = np.quantile(vv, [0.1, 0.25, 0.5, 0.75, 0.9])
                feats[ri, base : base + 12] = [
                    mu, sd, float(vv.min()), float(vv.max()),
                    float(q10), float(q25), float(q50), float(q75), float(q90),
                    float(np.sqrt(np.mean(vv * vv))),
                    float((mu - q50) / max(1e-6, sd)),
                    float(vv[-1] - vv[0]),
                ]
                feats[ri, base + 13] = float(vv.max() - vv.min())
    return feats


def _load_labels(prof_path: Path, indices: list[int]) -> dict[str, np.ndarray]:
    rows = [list(map(int, line.split())) for line in prof_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    col_map = {"cooler_condition": 0, "valve_condition": 1, "pump_leakage": 2, "hydraulic_accumulator": 3}
    return {
        comp: np.asarray([{int(c): i for i, c in enumerate(cls)}[rows[idx][col_map[comp]]] for idx in indices], dtype=np.int64)
        for comp, cls in HYDRAULIC_CLASS_MAP.items()
    }


def _risk_cov_and_5pct_target(probs: dict[str, np.ndarray], y_true: dict[str, np.ndarray], cal_probs: dict[str, np.ndarray], y_cal: dict[str, np.ndarray]) -> dict[str, Any]:
    """Compute AURC, ECE, and coverage at <=5% accepted error (threshold chosen ONLY on cal_ids)."""
    n_te = len(next(iter(y_true.values())))
    n_cal = len(next(iter(y_cal.values())))

    # Joint confidence = min over 4 components of max calibrated probability
    joint_conf_cal = np.min(np.vstack([np.max(cal_probs[c], axis=1) for c in HYDRAULIC_CLASS_MAP]), axis=0)
    joint_conf_te = np.min(np.vstack([np.max(probs[c], axis=1) for c in HYDRAULIC_CLASS_MAP]), axis=0)
    exact_ok_cal = np.ones(n_cal, dtype=bool)
    exact_ok_te = np.ones(n_te, dtype=bool)
    f1s: list[float] = []
    eces: list[float] = []
    for c, classes in HYDRAULIC_CLASS_MAP.items():
        pc = np.argmax(probs[c], axis=1)
        exact_ok_cal &= np.argmax(cal_probs[c], axis=1) == y_cal[c]
        exact_ok_te &= pc == y_true[c]
        f1s.append(float(f1_score(y_true[c], pc, labels=list(range(len(classes))), average="macro", zero_division=0)))
        ca = np.max(probs[c], axis=1)
        ok = (pc == y_true[c]).astype(np.float64)
        edges = np.linspace(0.0, 1.0, 11)
        ece = 0.0
        for bi in range(10):
            bm = (ca >= edges[bi]) & (ca <= edges[bi + 1] if bi == 9 else ca < edges[bi + 1])
            if bm.any():
                ece += float(bm.mean()) * abs(float(ok[bm].mean()) - float(ca[bm].mean()))
        eces.append(ece)

    # Search highest-coverage joint threshold on cal_ids achieving <= 5% error (min 5% coverage guard)
    best_thr = 1.01
    best_cal_cov = 0.0
    for thr in np.linspace(0.0, 0.999, 200):
        m = joint_conf_cal >= thr
        if int(m.sum()) >= max(10, int(0.05 * n_cal)):
            err = float(1.0 - exact_ok_cal[m].mean())
            if err <= 0.05 and float(m.mean()) >= best_cal_cov:
                best_cal_cov = float(m.mean())
                best_thr = float(thr)

    te_mask = joint_conf_te >= best_thr if best_thr <= 1.0 else np.zeros(n_te, dtype=bool)
    te_cov_at_5pct = float(te_mask.mean())
    te_err_at_5pct = float(1.0 - exact_ok_te[te_mask].mean()) if te_mask.any() else None

    # Full AURC (exact error)
    order = np.argsort(-joint_conf_te)
    cum_risk = np.cumsum(1.0 - exact_ok_te[order].astype(np.float64)) / np.arange(1, n_te + 1, dtype=np.float64)
    curve = [{"coverage": round(k / n_te, 3), "exact_error": round(float(cum_risk[k - 1]), 4)} for k in range(max(1, n_te // 10), n_te + 1, max(1, n_te // 10))]

    # Per-component coverage at <=5% error (threshold chosen ONLY on cal_ids!)
    per_comp: dict[str, Any] = {}
    for c in HYDRAULIC_CLASS_MAP:
        cc_cal = np.max(cal_probs[c], axis=1)
        ok_cal = np.argmax(cal_probs[c], axis=1) == y_cal[c]
        cc_te = np.max(probs[c], axis=1)
        ok_te = np.argmax(probs[c], axis=1) == y_true[c]
        b_thr = 1.01
        b_cov = 0.0
        for thr in np.linspace(0.0, 0.999, 200):
            mm = cc_cal >= thr
            if int(mm.sum()) >= max(10, int(0.05 * n_cal)) and float(1.0 - ok_cal[mm].mean()) <= 0.05 and float(mm.mean()) >= b_cov:
                b_cov = float(mm.mean())
                b_thr = float(thr)
        tm = cc_te >= b_thr if b_thr <= 1.0 else np.zeros(n_te, dtype=bool)
        per_comp[c] = {
            "macro_f1": round(float(f1_score(y_true[c], np.argmax(probs[c], axis=1), average="macro", zero_division=0)), 4),
            "cal_threshold_5pct": round(b_thr, 4) if b_thr <= 1.0 else None,
            "test_cov_at_cal_5pct": round(float(tm.mean()), 4),
            "test_err_at_cal_5pct": round(float(1.0 - ok_te[tm].mean()), 4) if tm.any() else None,
        }

    return {
        "mean_macro_f1": round(float(np.mean(f1s)), 4),
        "exact_4comp_acc_all": round(float(exact_ok_te.mean()), 4),
        "mean_ece": round(float(np.mean(eces)), 4),
        "aurc_exact_error": round(float(np.mean(cum_risk)), 4),
        "joint_5pct_cal_threshold": round(best_thr, 4) if best_thr <= 1.0 else None,
        "joint_5pct_cal_coverage": round(best_cal_cov, 4),
        "joint_5pct_test_coverage": round(te_cov_at_5pct, 4),
        "joint_5pct_test_error": round(te_err_at_5pct, 4) if te_err_at_5pct is not None else None,
        "risk_coverage_curve": curve,
        "per_component": per_comp,
    }


def _cnn_probs(svc: DiagnosticService, pre: dict[str, tuple[np.ndarray, np.ndarray]], indices: list[int]) -> dict[str, np.ndarray]:
    out: dict[str, list[np.ndarray]] = {c: [] for c in HYDRAULIC_CLASS_MAP}
    for j, raw_idx in enumerate(indices):
        ch_d: dict[str, list[float | None]] = {}
        m_d: dict[str, list[bool]] = {}
        for ch in HYDRAULIC_CHANNEL_ORDER:
            x = pre[ch][0][raw_idx]
            m = pre[ch][1][raw_idx]
            if x.size > 240:
                step = max(1, x.size // 240)
                x, m = x[::step][:240], m[::step][:240]
            ch_d[ch] = [None if not bool(mv) else float(xv) for xv, mv in zip(x, m, strict=True)]
            m_d[ch] = [bool(mv) for mv in m]
        rec, _ = svc.diagnose(sample_id=f"c185_{j}", work_unit_id="u", dataset_id="uci_hydraulic_447", group_id="eval", observed_until=60.0, channels=ch_d, masks=m_d)
        for c, classes in HYDRAULIC_CLASS_MAP.items():
            out[c].append(np.asarray([rec.component_probabilities[c][cn] for cn in classes], dtype=np.float64))
    return {c: np.vstack(v) for c, v in out.items()}


def main() -> int:
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    cache = np.load("data/raw/uci_hydraulic_447/parsed_cache.npz")
    pre = {ch: (np.asarray(cache[f"x_{ch}"], dtype=np.float32), np.asarray(cache[f"m_{ch}"], dtype=bool)) for ch in HYDRAULIC_CHANNEL_ORDER}
    split = json.loads(Path("artifacts/runs/stage1_uci447_seed42/split_manifest.json").read_text(encoding="utf-8"))
    prof_path = Path("data/raw/uci_hydraulic_447/extracted/profile.txt")
    tr_idx = [int(s.rsplit("_c", 1)[1]) for s in split["train_ids"]]
    cal_idx = [int(s.rsplit("_c", 1)[1]) for s in split["calibration_ids"]]
    te_idx = [int(s.rsplit("_c", 1)[1]) for s in split["test_ids"]]

    X_tr = _extract_rich_features(pre, tr_idx)
    X_cal = _extract_rich_features(pre, cal_idx)
    X_te = _extract_rich_features(pre, te_idx)
    y_tr = _load_labels(prof_path, tr_idx)
    y_cal = _load_labels(prof_path, cal_idx)
    y_te = _load_labels(prof_path, te_idx)

    scaler = StandardScaler().fit(X_tr)
    X_tr_s, X_cal_s, X_te_s = scaler.transform(X_tr), scaler.transform(X_cal), scaler.transform(X_te)

    # 1. LogisticRegression (238 features) + cal-only temperature scaling
    lr_cal_raw, lr_te_raw = {}, {}
    lr_cal_logits, lr_te_logits = {}, {}
    for c in HYDRAULIC_CLASS_MAP:
        clf = LogisticRegression(C=1.0, max_iter=1500, class_weight="balanced", random_state=42).fit(X_tr_s, y_tr[c])
        lr_cal_raw[c] = clf.predict_proba(X_cal_s)
        lr_te_raw[c] = clf.predict_proba(X_te_s)
        lr_cal_logits[c] = np.log(np.clip(lr_cal_raw[c], 1e-12, 1.0))
        lr_te_logits[c] = np.log(np.clip(lr_te_raw[c], 1e-12, 1.0))
    lr_cal_obj = TemperatureCalibrator.fit(lr_cal_logits, y_cal)
    lr_cal_obj.version = "c185_lr_temp"
    lr_temps = lr_cal_obj.temperatures
    lr_cal_t = lr_cal_obj.transform_logits(lr_cal_logits)
    lr_te_t = lr_cal_obj.transform_logits(lr_te_logits)

    # 2. XGBoost (238 features) + cal-only temperature scaling
    xgb_cal_logits, xgb_te_logits = {}, {}
    for c in HYDRAULIC_CLASS_MAP:
        clf_x = XGBClassifier(n_estimators=120, max_depth=4, learning_rate=0.08, random_state=42, n_jobs=2, eval_metric="mlogloss")
        clf_x.fit(X_tr, y_tr[c])
        xgb_cal_logits[c] = np.log(np.clip(clf_x.predict_proba(X_cal), 1e-12, 1.0))
        xgb_te_logits[c] = np.log(np.clip(clf_x.predict_proba(X_te), 1e-12, 1.0))
    xgb_cal_obj = TemperatureCalibrator.fit(xgb_cal_logits, y_cal)
    xgb_cal_obj.version = "c185_xgb_temp"
    xgb_temps = xgb_cal_obj.temperatures
    xgb_cal_t = xgb_cal_obj.transform_logits(xgb_cal_logits)
    xgb_te_t = xgb_cal_obj.transform_logits(xgb_te_logits)

    # 3. Active cnn1d_uci447@1.1.0 (already temp-scaled on cal_ids)
    svc = DiagnosticService.from_default_registry(allow_unverified_empty=False)
    cnn_cal = _cnn_probs(svc, pre, cal_idx)
    cnn_te = _cnn_probs(svc, pre, te_idx)

    # 4. Calibrated Soft-Voting Ensemble (0.45 LR + 0.35 XGB + 0.20 CNN1D)
    ens_cal = {c: 0.45 * lr_cal_t[c] + 0.35 * xgb_cal_t[c] + 0.20 * cnn_cal[c] for c in HYDRAULIC_CLASS_MAP}
    ens_te = {c: 0.45 * lr_te_t[c] + 0.35 * xgb_te_t[c] + 0.20 * cnn_te[c] for c in HYDRAULIC_CLASS_MAP}

    results = {
        "logistic_regression_238_temp": _risk_cov_and_5pct_target(lr_te_t, y_te, lr_cal_t, y_cal),
        "xgboost_238_temp": _risk_cov_and_5pct_target(xgb_te_t, y_te, xgb_cal_t, y_cal),
        "cnn1d_uci447_1_1_0": _risk_cov_and_5pct_target(cnn_te, y_te, cnn_cal, y_cal),
        "calibrated_ensemble_lr_xgb_cnn": _risk_cov_and_5pct_target(ens_te, y_te, ens_cal, y_cal),
    }

    # Detailed per-class report & confusion matrices for top model (C186)
    best_name = max(results.items(), key=lambda kv: kv[1]["mean_macro_f1"])[0]
    best_probs = {"logistic_regression_238_temp": lr_te_t, "xgboost_238_temp": xgb_te_t, "cnn1d_uci447_1_1_0": cnn_te, "calibrated_ensemble_lr_xgb_cnn": ens_te}[best_name]
    detailed = {
        c: {
            "confusion_matrix": confusion_matrix(y_te[c], np.argmax(best_probs[c], axis=1)).tolist(),
            "classification_report": classification_report(y_te[c], np.argmax(best_probs[c], axis=1), target_names=list(HYDRAULIC_CLASS_MAP[c]), output_dict=True, zero_division=0),
        }
        for c in HYDRAULIC_CLASS_MAP
    }

    payload = {
        "suite": "c185_c186_selective_classification_and_reproducibility",
        "dataset_id": "uci_hydraulic_447",
        "split_hash": split.get("sha256", ""),
        "n_train": len(tr_idx),
        "n_cal": len(cal_idx),
        "n_test": len(te_idx),
        "temperatures": {"lr": lr_temps, "xgb": xgb_temps},
        "models": results,
        "best_model_by_macro_f1": best_name,
        "best_model_per_class_and_confusion": detailed,
        "note": "All temperatures and <=5% error thresholds fitted strictly on calibration_ids (ZERO test leakage). If 5% joint exact error is unreachable at useful coverage, reported honestly.",
    }
    OUT_JSON.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    for k, v in results.items():
        print(f"{k:32s} F1={v['mean_macro_f1']:.4f} exact_acc={v['exact_4comp_acc_all']:.4f} ECE={v['mean_ece']:.4f} AURC={v['aurc_exact_error']:.4f} | 5%cal_cov={v['joint_5pct_cal_coverage']:.3f} -> test_cov={v['joint_5pct_test_coverage']:.3f} test_err={v['joint_5pct_test_error']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
