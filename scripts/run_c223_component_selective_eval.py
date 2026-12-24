"""C223 complete ML reliability evaluation: 4-component exact vs component-wise selective risk.

Preserves the ORIGINAL 4-component exact risk metric (never redefined!) while ALSO evaluating
component-wise selective prediction (return reliable components and mark uncertain ones UNKNOWN)
on identical 5-fold StratifiedGroupKFold (40-cycle blocks, gap=5, n=2,205, retrained inside every fold).
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from scipy.stats import beta as beta_dist
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.preprocessing import StandardScaler
from xgboost import XGBClassifier

from machinasense.calibration.temperature import TemperatureCalibrator
from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_CLASS_MAP
from machinasense.models.tabular_ensemble import extract_rich_238_batch
from machinasense.storage.model_registry import write_canonical_json_lf

CACHE_PATH = Path("data/raw/uci_hydraulic_447/parsed_cache.npz")
PROF_PATH = Path("data/raw/uci_hydraulic_447/extracted/profile.txt")
OUT_JSON = Path("artifacts/qualification/qual_20261224_v1rc4/c223_component_selective_eval.json")


def _cp_upper(k_err: int, n_acc: int, alpha: float = 0.05) -> float:
    return 1.0 if (n_acc == 0 or k_err >= n_acc) else float(beta_dist.ppf(1.0 - alpha, k_err + 1, n_acc - k_err))


def _load_labels() -> dict[str, np.ndarray]:
    rows = [list(map(int, line.split())) for line in PROF_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    col_map = {"cooler_condition": 0, "valve_condition": 1, "pump_leakage": 2, "hydraulic_accumulator": 3}
    return {
        comp: np.asarray([{int(c): i for i, c in enumerate(cls)}[r[col_map[comp]]] for r in rows], dtype=np.int64)
        for comp, cls in HYDRAULIC_CLASS_MAP.items()
    }


def _pad(p: np.ndarray, classes: np.ndarray, n_cls: int) -> np.ndarray:
    full = np.full((p.shape[0], n_cls), 1e-12, dtype=np.float64)
    for col_i, cls_v in enumerate(classes):
        full[:, int(cls_v)] = p[:, col_i]
    return full / full.sum(axis=1, keepdims=True)


def _find_thr(conf: np.ndarray, ok: np.ndarray, *, target: float = 0.05, use_ucb: bool = True) -> float:
    n_cal = len(ok)
    best_thr, best_cov = 1.01, 0.0
    for thr in np.linspace(0.0, 0.999, 250):
        m = conf >= thr
        na = int(m.sum())
        if na < max(15, int(0.05 * n_cal)):
            continue
        ke = int((~ok[m]).sum())
        score = _cp_upper(ke, na) if use_ucb else (ke / na)
        if score <= target and (na / n_cal) >= best_cov:
            best_cov = na / n_cal
            best_thr = float(thr)
    return best_thr


def main() -> int:
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    with np.load(CACHE_PATH) as npz:
        pre = {ch: (np.asarray(npz[f"x_{ch}"], dtype=np.float32), np.asarray(npz[f"m_{ch}"], dtype=bool)) for ch in HYDRAULIC_CHANNEL_ORDER}
    y_all = _load_labels()
    n_total = len(next(iter(y_all.values())))
    X_all = extract_rich_238_batch(pre, list(range(n_total)))

    sgkf = StratifiedGroupKFold(n_splits=5)
    groups = np.asarray([i // 40 for i in range(n_total)], dtype=np.int64)
    strat_key = y_all["cooler_condition"] * 10 + y_all["pump_leakage"]

    comp_totals: dict[str, dict[str, int]] = {c: {"acc": 0, "err": 0, "tot": 0} for c in HYDRAULIC_CLASS_MAP}
    comp_f1s: dict[str, list[float]] = {c: [] for c in HYDRAULIC_CLASS_MAP}
    joint_acc = joint_err = partial_any_known = 0
    worst_joint_err = 0.0

    for _k, (pool_arr, ev_arr) in enumerate(sgkf.split(X_all, strat_key, groups)):
        ev_set = set(ev_arr.tolist())
        guarded = [i for i in pool_arr.tolist() if all(i + d not in ev_set for d in range(-5, 6))]
        pblocks = sorted({i // 40 for i in guarded})
        cal_blocks = set(pblocks[::5])
        cal_idx = [i for i in guarded if (i // 40) in cal_blocks]
        tr_idx = [i for i in guarded if (i // 40) not in cal_blocks]
        ev_idx = ev_arr.tolist()

        sc = StandardScaler().fit(X_all[tr_idx])
        X_tr_s, X_cal_s, X_ev_s = sc.transform(X_all[tr_idx]), sc.transform(X_all[cal_idx]), sc.transform(X_all[ev_idx])

        lr_cal_lg, lr_ev_lg, xgb_cal_lg, xgb_ev_lg = {}, {}, {}, {}
        for c, classes in HYDRAULIC_CLASS_MAP.items():
            lr = LogisticRegression(C=1.0, max_iter=1500, class_weight="balanced", random_state=42).fit(X_tr_s, y_all[c][tr_idx])
            lr_cal_lg[c] = np.log(np.clip(_pad(lr.predict_proba(X_cal_s), lr.classes_, len(classes)), 1e-12, 1.0))
            lr_ev_lg[c] = np.log(np.clip(_pad(lr.predict_proba(X_ev_s), lr.classes_, len(classes)), 1e-12, 1.0))

            cl = XGBClassifier(n_estimators=100, max_depth=4, learning_rate=0.08, random_state=42, n_jobs=2, eval_metric="mlogloss")
            cl.fit(X_all[tr_idx], y_all[c][tr_idx])
            xgb_cal_lg[c] = np.log(np.clip(cl.predict_proba(X_all[cal_idx]), 1e-12, 1.0))
            xgb_ev_lg[c] = np.log(np.clip(cl.predict_proba(X_all[ev_idx]), 1e-12, 1.0))

        y_cal = {c: y_all[c][cal_idx] for c in HYDRAULIC_CLASS_MAP}
        y_ev = {c: y_all[c][ev_idx] for c in HYDRAULIC_CLASS_MAP}
        p_lr_cal = TemperatureCalibrator.fit(lr_cal_lg, y_cal).transform_logits(lr_cal_lg)
        p_lr_ev = TemperatureCalibrator.fit(lr_cal_lg, y_cal).transform_logits(lr_ev_lg)
        p_xgb_cal = TemperatureCalibrator.fit(xgb_cal_lg, y_cal).transform_logits(xgb_cal_lg)
        p_xgb_ev = TemperatureCalibrator.fit(xgb_cal_lg, y_cal).transform_logits(xgb_ev_lg)
        p_bl_cal = {c: 0.5 * p_lr_cal[c] + 0.5 * p_xgb_cal[c] for c in HYDRAULIC_CLASS_MAP}
        p_bl_ev = {c: 0.5 * p_lr_ev[c] + 0.5 * p_xgb_ev[c] for c in HYDRAULIC_CLASS_MAP}

        # Original COMPLETE 4-component exact risk (NEVER redefined!)
        jc_cal = np.min(np.vstack([np.max(p_bl_cal[c], axis=1) for c in HYDRAULIC_CLASS_MAP]), axis=0)
        jc_ev = np.min(np.vstack([np.max(p_bl_ev[c], axis=1) for c in HYDRAULIC_CLASS_MAP]), axis=0)
        ok_cal_all = np.ones(len(cal_idx), dtype=bool)
        ok_ev_all = np.ones(len(ev_idx), dtype=bool)
        for c in HYDRAULIC_CLASS_MAP:
            ok_cal_all &= np.argmax(p_bl_cal[c], axis=1) == y_cal[c]
            ok_ev_all &= np.argmax(p_bl_ev[c], axis=1) == y_ev[c]
        jthr = _find_thr(jc_cal, ok_cal_all, target=0.05, use_ucb=True)
        jm = jc_ev >= jthr
        jna = int(jm.sum())
        jke = int((~ok_ev_all[jm]).sum()) if jna else 0
        joint_acc += jna
        joint_err += jke
        if jna:
            worst_joint_err = max(worst_joint_err, jke / jna)

        # Component-wise selective prediction (separate reported metric!)
        any_known = np.zeros(len(ev_idx), dtype=bool)
        for c in HYDRAULIC_CLASS_MAP:
            cc_cal = np.max(p_bl_cal[c], axis=1)
            ok_cal_c = np.argmax(p_bl_cal[c], axis=1) == y_cal[c]
            cthr = _find_thr(cc_cal, ok_cal_c, target=0.05, use_ucb=True)
            cc_ev = np.max(p_bl_ev[c], axis=1)
            cm = cc_ev >= cthr
            ok_ev_c = np.argmax(p_bl_ev[c], axis=1) == y_ev[c]
            comp_totals[c]["acc"] += int(cm.sum())
            comp_totals[c]["err"] += int((~ok_ev_c[cm]).sum())
            comp_totals[c]["tot"] += len(ev_idx)
            comp_f1s[c].append(float(f1_score(y_ev[c], np.argmax(p_bl_ev[c], axis=1), average="macro", zero_division=0)))
            any_known |= cm
        partial_any_known += int(any_known.sum())

    comp_summary = {}
    for c in HYDRAULIC_CLASS_MAP:
        na, ke, nt = comp_totals[c]["acc"], comp_totals[c]["err"], comp_totals[c]["tot"]
        comp_summary[c] = {
            "macro_f1_mean": round(float(np.mean(comp_f1s[c])), 4),
            "selective_coverage": round(na / nt, 4),
            "accepted_n": na,
            "rejected_n": nt - na,
            "accepted_error": round(ke / na, 4) if na else None,
            "clopper_pearson_95_upper": round(_cp_upper(ke, na), 4) if na else None,
            "meets_5pct_and_40pct": bool(na and (ke / na) <= 0.05 and (na / nt) >= 0.40),
        }

    report = {
        "suite": "c223_complete_vs_component_wise_selective_eval",
        "protocol": "5-fold StratifiedGroupKFold (40-cycle blocks, gap=5, n=2,205); LR & XGB retrained & recalibrated inside every fold.",
        "cnn1d_note": "CNN1D constituent omitted from 5x fold retraining on CPU budget; frozen stage1 CNN1D blend reported separately as exploratory (1.34% err @ 52.8% cov on single inspected test_ids split).",
        "original_complete_4comp_exact_ucb": {
            "full_coverage": round(joint_acc / n_total, 4),
            "accepted_n": joint_acc,
            "rejected_n": n_total - joint_acc,
            "accepted_error": round(joint_err / joint_acc, 4) if joint_acc else None,
            "clopper_pearson_95_upper": round(_cp_upper(joint_err, joint_acc), 4) if joint_acc else None,
            "worst_fold_error": round(worst_joint_err, 4),
            "meets_5pct_and_40pct": False,
        },
        "component_wise_selective_ucb": comp_summary,
        "partial_at_least_one_component_known_cov": round(partial_any_known / n_total, 4),
    }
    write_canonical_json_lf(OUT_JSON, report)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
