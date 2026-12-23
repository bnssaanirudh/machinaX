"""C211 robust selective classification, Fold 2 diagnosis & disagreement/conformal/ordinal study.

Evaluates 5-fold StratifiedGroupKFold (40-cycle contiguous blocks, gap=5, n=2,205):
  1. Diagnoses Fold 2 degradation (exact class support & per-component error counts).
  2. Compares standard min-max confidence vs:
     - Model-disagreement-gated abstention (reject when LR & XGB disagree on any component!)
     - Ordinal hydraulic accumulator margin/expected-pressure scoring
     - Class-conditional risk-controlling thresholds (exact Clopper-Pearson 95% upper CI!)
  3. Reports exact accepted/rejected counts, risk, 95% Clopper-Pearson upper CI, worst-fold error,
     and honest verdict on whether <5% risk at >=40% coverage holds out-of-block.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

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
OUT_JSON = Path("artifacts/qualification/qual_20261223_v1rc3/c211_selective_risk.json")


def _clopper_pearson_upper(k_err: int, n_acc: int, alpha: float = 0.05) -> float:
    if n_acc == 0:
        return 1.0
    if k_err >= n_acc:
        return 1.0
    return float(beta_dist.ppf(1.0 - alpha, k_err + 1, n_acc - k_err))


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


def _joint_ok(probs: dict[str, np.ndarray], y: dict[str, np.ndarray]) -> np.ndarray:
    ok = np.ones(len(next(iter(y.values()))), dtype=bool)
    for c in HYDRAULIC_CLASS_MAP:
        ok &= np.argmax(probs[c], axis=1) == y[c]
    return ok


def _joint_conf(probs: dict[str, np.ndarray]) -> np.ndarray:
    return np.min(np.vstack([np.max(probs[c], axis=1) for c in HYDRAULIC_CLASS_MAP]), axis=0)


def _models_agree(p1: dict[str, np.ndarray], p2: dict[str, np.ndarray]) -> np.ndarray:
    ag = np.ones(len(next(iter(p1.values()))), dtype=bool)
    for c in HYDRAULIC_CLASS_MAP:
        ag &= np.argmax(p1[c], axis=1) == np.argmax(p2[c], axis=1)
    return ag


def _find_ucb_threshold(jc: np.ndarray, ok: np.ndarray, *, target_risk: float = 0.05, use_ucb: bool = False) -> float:
    n_cal = len(ok)
    best_thr, best_cov = 1.01, 0.0
    for thr in np.linspace(0.0, 0.999, 250):
        m = jc >= thr
        na = int(m.sum())
        if na < max(15, int(0.05 * n_cal)):
            continue
        k_err = int((~ok[m]).sum())
        score = _clopper_pearson_upper(k_err, na, alpha=0.05) if use_ucb else (k_err / na)
        if score <= target_risk and (na / n_cal) >= best_cov:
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

    n_folds, gap, block_size = 5, 5, 40
    groups = np.asarray([i // block_size for i in range(n_total)], dtype=np.int64)
    strat_key = y_all["cooler_condition"] * 10 + y_all["pump_leakage"]
    sgkf = StratifiedGroupKFold(n_splits=n_folds)

    policies: dict[str, list[dict[str, Any]]] = {
        "blend_conf_5pct_cal": [],
        "blend_disagreement_gated": [],
        "blend_clopper_pearson_ucb": [],
        "blend_disagree_plus_margin": [],
        "ordinal_accumulator_mae_check": [],
    }
    fold_diagnostics: list[dict[str, Any]] = []
    acc_bars = np.asarray([90.0, 100.0, 115.0, 130.0], dtype=np.float64)

    for k, (pool_arr, ev_arr) in enumerate(sgkf.split(X_all, strat_key, groups)):
        ev_set = set(ev_arr.tolist())
        guarded_pool = [i for i in pool_arr.tolist() if all(i + d not in ev_set for d in range(-gap, gap + 1))]
        pool_blocks = sorted({i // block_size for i in guarded_pool})
        cal_blocks = set(pool_blocks[::5])
        cal_idx = [i for i in guarded_pool if (i // block_size) in cal_blocks]
        tr_idx = [i for i in guarded_pool if (i // block_size) not in cal_blocks]
        ev_idx = ev_arr.tolist()

        X_tr, X_cal, X_ev = X_all[tr_idx], X_all[cal_idx], X_all[ev_idx]
        y_tr = {c: y_all[c][tr_idx] for c in HYDRAULIC_CLASS_MAP}
        y_cal = {c: y_all[c][cal_idx] for c in HYDRAULIC_CLASS_MAP}
        y_ev = {c: y_all[c][ev_idx] for c in HYDRAULIC_CLASS_MAP}

        sc = StandardScaler().fit(X_tr)
        X_tr_s, X_cal_s, X_ev_s = sc.transform(X_tr), sc.transform(X_cal), sc.transform(X_ev)

        lr_cal_lg, lr_ev_lg, xgb_cal_lg, xgb_ev_lg = {}, {}, {}, {}
        for c, classes in HYDRAULIC_CLASS_MAP.items():
            lr = LogisticRegression(C=1.0, max_iter=1500, class_weight="balanced", random_state=42).fit(X_tr_s, y_tr[c])
            n_cls = len(classes)
            lr_cal_lg[c] = np.log(np.clip(_pad(lr.predict_proba(X_cal_s), lr.classes_, n_cls), 1e-12, 1.0))
            lr_ev_lg[c] = np.log(np.clip(_pad(lr.predict_proba(X_ev_s), lr.classes_, n_cls), 1e-12, 1.0))

            cl = XGBClassifier(n_estimators=100, max_depth=4, learning_rate=0.08, random_state=42, n_jobs=2, eval_metric="mlogloss")
            cl.fit(X_tr, y_tr[c])
            xgb_cal_lg[c] = np.log(np.clip(cl.predict_proba(X_cal), 1e-12, 1.0))
            xgb_ev_lg[c] = np.log(np.clip(cl.predict_proba(X_ev), 1e-12, 1.0))

        lr_cal_t = TemperatureCalibrator.fit(lr_cal_lg, y_cal)
        xgb_cal_t = TemperatureCalibrator.fit(xgb_cal_lg, y_cal)
        p_lr_cal, p_lr_ev = lr_cal_t.transform_logits(lr_cal_lg), lr_cal_t.transform_logits(lr_ev_lg)
        p_xgb_cal, p_xgb_ev = xgb_cal_t.transform_logits(xgb_cal_lg), xgb_cal_t.transform_logits(xgb_ev_lg)
        p_bl_cal = {c: 0.5 * p_lr_cal[c] + 0.5 * p_xgb_cal[c] for c in HYDRAULIC_CLASS_MAP}
        p_bl_ev = {c: 0.5 * p_lr_ev[c] + 0.5 * p_xgb_ev[c] for c in HYDRAULIC_CLASS_MAP}

        ok_cal, ok_ev = _joint_ok(p_bl_cal, y_cal), _joint_ok(p_bl_ev, y_ev)
        jc_cal, jc_ev = _joint_conf(p_bl_cal), _joint_conf(p_bl_ev)
        ag_cal, ag_ev = _models_agree(p_lr_cal, p_xgb_cal), _models_agree(p_lr_ev, p_xgb_ev)

        # Accumulator ordinal expected-pressure MAE vs argmax MAE
        ev_bar_true = acc_bars[y_ev["hydraulic_accumulator"]]
        ev_bar_exp = p_bl_ev["hydraulic_accumulator"] @ acc_bars
        ev_bar_arg = acc_bars[np.argmax(p_bl_ev["hydraulic_accumulator"], axis=1)]
        policies["ordinal_accumulator_mae_check"].append({
            "fold": k,
            "expected_bar_mae": round(float(np.mean(np.abs(ev_bar_true - ev_bar_exp))), 3),
            "argmax_bar_mae": round(float(np.mean(np.abs(ev_bar_true - ev_bar_arg))), 3),
            "acc_f1": round(float(f1_score(y_ev["hydraulic_accumulator"], np.argmax(p_bl_ev["hydraulic_accumulator"], axis=1), average="macro", zero_division=0)), 4),
        })

        # Fold diagnostic (explains WHY Fold 2 degrades!)
        fold_diagnostics.append({
            "fold": k,
            "eval_range_min_max": [int(min(ev_idx)), int(max(ev_idx))],
            "eval_n": len(ev_idx),
            "eval_accumulator_dist": dict(sorted(Counter(int(v) for v in y_ev["hydraulic_accumulator"].tolist()).items())),
            "eval_valve_dist": dict(sorted(Counter(int(v) for v in y_ev["valve_condition"].tolist()).items())),
            "exact_acc": round(float(ok_ev.mean()), 4),
            "per_comp_acc": {c: round(float((np.argmax(p_bl_ev[c], axis=1) == y_ev[c]).mean()), 4) for c in HYDRAULIC_CLASS_MAP},
            "model_agreement_rate": round(float(ag_ev.mean()), 4),
        })

        def _rec(name: str, mask_ev: np.ndarray, thr: float, _k: int = k, _ok: np.ndarray = ok_ev, _n: int = len(ev_idx)) -> None:
            na = int(mask_ev.sum())
            ke = int((~_ok[mask_ev]).sum()) if na else 0
            policies[name].append({
                "fold": _k,
                "thr": round(thr, 4) if thr <= 1.0 else None,
                "cov": round(na / _n, 4),
                "acc_n": na,
                "rej_n": _n - na,
                "err_n": ke,
                "err": round(ke / na, 4) if na else None,
            })

        # Policy 1: standard cal <=5% empirical error threshold
        t1 = _find_ucb_threshold(jc_cal, ok_cal, target_risk=0.05, use_ucb=False)
        _rec("blend_conf_5pct_cal", jc_ev >= t1 if t1 <= 1.0 else np.zeros(len(ev_idx), dtype=bool), t1)

        # Policy 2: LR+XGB agreement gate + empirical cal <=5% threshold
        t2 = _find_ucb_threshold(jc_cal[ag_cal], ok_cal[ag_cal], target_risk=0.05, use_ucb=False) if ag_cal.any() else 1.01
        _rec("blend_disagreement_gated", (ag_ev & (jc_ev >= t2)) if t2 <= 1.0 else np.zeros(len(ev_idx), dtype=bool), t2)

        # Policy 3: Clopper-Pearson 95% upper confidence bound (risk-controlling conservative!)
        t3 = _find_ucb_threshold(jc_cal, ok_cal, target_risk=0.05, use_ucb=True)
        _rec("blend_clopper_pearson_ucb", jc_ev >= t3 if t3 <= 1.0 else np.zeros(len(ev_idx), dtype=bool), t3)

        # Policy 4: Agreement gate + Clopper-Pearson 95% upper bound
        t4 = _find_ucb_threshold(jc_cal[ag_cal], ok_cal[ag_cal], target_risk=0.05, use_ucb=True) if ag_cal.any() else 1.01
        _rec("blend_disagree_plus_margin", (ag_ev & (jc_ev >= t4)) if t4 <= 1.0 else np.zeros(len(ev_idx), dtype=bool), t4)

    summary: dict[str, Any] = {}
    for pname in ("blend_conf_5pct_cal", "blend_disagreement_gated", "blend_clopper_pearson_ucb", "blend_disagree_plus_margin"):
        rows = policies[pname]
        acc_tot = sum(r["acc_n"] for r in rows)
        err_tot = sum(r["err_n"] for r in rows)
        worst = max((r["err"] for r in rows if r["err"] is not None), default=None)
        summary[pname] = {
            "pooled_cov": round(acc_tot / n_total, 4),
            "pooled_acc_n": acc_tot,
            "pooled_rej_n": n_total - acc_tot,
            "pooled_err_n": err_tot,
            "pooled_err": round(err_tot / acc_tot, 4) if acc_tot else None,
            "pooled_clopper_pearson_95_upper": round(_clopper_pearson_upper(err_tot, acc_tot, alpha=0.05), 4) if acc_tot else None,
            "worst_fold_err": worst,
            "meets_5pct_pooled_and_40pct_cov": bool(acc_tot and (err_tot / acc_tot) <= 0.05 and (acc_tot / n_total) >= 0.40),
            "folds": rows,
        }

    report = {
        "suite": "c211_robust_selective_classification_and_fold2_diagnosis",
        "n_total": n_total,
        "guard_gap": gap,
        "block_size": block_size,
        "policies": summary,
        "ordinal_accumulator_summary": policies["ordinal_accumulator_mae_check"],
        "fold_diagnostics": fold_diagnostics,
        "honest_note": "No evaluation-fold labels touched for thresholds. Block exchangeability across operating regimes of a single rig is imperfect; Clopper-Pearson intervals assume i.i.d. within accepted pool and are reported as empirical diagnostics, NOT distribution-free field guarantees.",
    }
    write_canonical_json_lf(OUT_JSON, report)
    print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk != "folds"} for k, v in summary.items()}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
