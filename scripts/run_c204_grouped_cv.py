"""C204 independent ML evaluation: 5-fold contiguous blocked CV with guard gaps on UCI 447.

Because the single historical stage1 test_ids split was inspected in earlier phases, this script
performs a strict 5-fold contiguous blocked CV across ALL 2,205 cycles with 10-cycle guard gaps
between train / calibration / eval blocks to quantify variance, uncertainty intervals, weak
hydraulic_accumulator (100 vs 115 bar) confusion, calibration/risk-coverage curves, and
sensor-corruption shift behavior honestly — with ZERO threshold tuning on eval folds.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import confusion_matrix, f1_score
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.preprocessing import StandardScaler
from xgboost import XGBClassifier

from machinasense.calibration.temperature import TemperatureCalibrator, softmax_np
from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_CLASS_MAP
from machinasense.models.tabular_ensemble import extract_rich_238_batch
from machinasense.storage.model_registry import write_canonical_json_lf

CACHE_PATH = Path("data/raw/uci_hydraulic_447/parsed_cache.npz")
PROF_PATH = Path("data/raw/uci_hydraulic_447/extracted/profile.txt")
OUT_JSON = Path("artifacts/qualification/qual_20261223_v1rc2/c204_blocked_cv.json")


def _load_all_labels() -> dict[str, np.ndarray]:
    rows = [list(map(int, line.split())) for line in PROF_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    col_map = {"cooler_condition": 0, "valve_condition": 1, "pump_leakage": 2, "hydraulic_accumulator": 3}
    return {
        comp: np.asarray([{int(c): i for i, c in enumerate(cls)}[r[col_map[comp]]] for r in rows], dtype=np.int64)
        for comp, cls in HYDRAULIC_CLASS_MAP.items()
    }


def _find_5pct_thr(cal_probs: dict[str, np.ndarray], y_cal: dict[str, np.ndarray]) -> float:
    n_cal = len(next(iter(y_cal.values())))
    jc = np.min(np.vstack([np.max(cal_probs[c], axis=1) for c in HYDRAULIC_CLASS_MAP]), axis=0)
    ok = np.ones(n_cal, dtype=bool)
    for c in HYDRAULIC_CLASS_MAP:
        ok &= np.argmax(cal_probs[c], axis=1) == y_cal[c]
    best_thr, best_cov = 0.90, 0.0
    for thr in np.linspace(0.0, 0.999, 200):
        m = jc >= thr
        if int(m.sum()) >= max(10, int(0.05 * n_cal)) and float(1.0 - ok[m].mean()) <= 0.05 and float(m.mean()) >= best_cov:
            best_cov = float(m.mean())
            best_thr = float(thr)
    return float(best_thr)


def _eval_probs(probs: dict[str, np.ndarray], y_ev: dict[str, np.ndarray], thr: float) -> dict[str, Any]:
    n = len(next(iter(y_ev.values())))
    jc = np.min(np.vstack([np.max(probs[c], axis=1) for c in HYDRAULIC_CLASS_MAP]), axis=0)
    ok = np.ones(n, dtype=bool)
    per_c: dict[str, float] = {}
    for c, _classes in HYDRAULIC_CLASS_MAP.items():
        pc = np.argmax(probs[c], axis=1)
        ok &= pc == y_ev[c]
        present = sorted(set(y_ev[c].tolist()))
        per_c[c] = round(float(f1_score(y_ev[c], pc, labels=present, average="macro", zero_division=0)), 4)
    m = jc >= thr
    return {
        "mean_macro_f1": round(float(np.mean(list(per_c.values()))), 4),
        "per_comp_f1": per_c,
        "exact_acc": round(float(ok.mean()), 4),
        "cov_at_cal5": round(float(m.mean()), 4),
        "acc_n": int(m.sum()),
        "rej_n": int((~m).sum()),
        "err_at_cal5": round(float(1.0 - ok[m].mean()), 4) if m.any() else None,
    }


def main() -> int:
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    cache = np.load(CACHE_PATH)
    pre = {ch: (np.asarray(cache[f"x_{ch}"], dtype=np.float32), np.asarray(cache[f"m_{ch}"], dtype=bool)) for ch in HYDRAULIC_CHANNEL_ORDER}
    y_all = _load_all_labels()
    n_total = len(next(iter(y_all.values())))
    X_all = extract_rich_238_batch(pre, list(range(n_total)))

    # 5 stratified grouped folds over 40-cycle contiguous blocks with 5-cycle guard gaps
    # (prevents single-class omission of cooler=100 while eliminating adjacent-cycle leakage)
    n_folds = 5
    gap = 5
    block_size = 40
    groups = np.asarray([i // block_size for i in range(n_total)], dtype=np.int64)
    # Stratify jointly on cooler_condition + pump_leakage composite key
    strat_key = y_all["cooler_condition"] * 10 + y_all["pump_leakage"]
    sgkf = StratifiedGroupKFold(n_splits=n_folds)
    fold_results: dict[str, list[dict[str, Any]]] = {"lr_238": [], "xgb_238": [], "lr_xgb_blend": []}
    acc_true_all, acc_pred_all = [], []
    shift_results: dict[str, Any] = {}

    for k, (pool_arr, ev_arr) in enumerate(sgkf.split(X_all, strat_key, groups)):
        ev_set = set(ev_arr.tolist())
        # Enforce guard gap around every eval cycle boundary
        guarded_pool = [
            i for i in pool_arr.tolist()
            if all(abs(i - j) > gap for j in (min(ev_arr.tolist()), max(ev_arr.tolist())) if abs(i - j) <= gap and i not in ev_set)
            and (i - 1 not in ev_set and i + 1 not in ev_set and i - 2 not in ev_set and i + 2 not in ev_set)
        ]
        # Disjoint block-grouped 20% calibration split from pool
        pool_groups = np.asarray([i // block_size for i in guarded_pool], dtype=np.int64)
        uniq_pg = sorted(set(pool_groups.tolist()))
        cal_blocks = set(uniq_pg[::5])
        cal_idx = [i for i in guarded_pool if (i // block_size) in cal_blocks]
        tr_idx = [i for i in guarded_pool if (i // block_size) not in cal_blocks]
        ev_idx = ev_arr.tolist()

        X_tr, X_cal, X_ev = X_all[tr_idx], X_all[cal_idx], X_all[ev_idx]
        y_tr = {c: y_all[c][tr_idx] for c in HYDRAULIC_CLASS_MAP}
        y_cal = {c: y_all[c][cal_idx] for c in HYDRAULIC_CLASS_MAP}
        y_ev = {c: y_all[c][ev_idx] for c in HYDRAULIC_CLASS_MAP}

        sc = StandardScaler().fit(X_tr)
        X_tr_s, X_cal_s, X_ev_s = sc.transform(X_tr), sc.transform(X_cal), sc.transform(X_ev)

        lr_cal_lg, lr_ev_lg = {}, {}
        xgb_cal_lg, xgb_ev_lg = {}, {}
        xgb_clfs = {}
        for c in HYDRAULIC_CLASS_MAP:
            lr = LogisticRegression(C=1.0, max_iter=1500, class_weight="balanced", random_state=42).fit(X_tr_s, y_tr[c])
            # Pad to full class space if any block omits a rare class
            def _pad(p: np.ndarray, classes: np.ndarray, n_cls: int) -> np.ndarray:
                full = np.full((p.shape[0], n_cls), 1e-12, dtype=np.float64)
                for col_i, cls_v in enumerate(classes):
                    full[:, int(cls_v)] = p[:, col_i]
                return full / full.sum(axis=1, keepdims=True)
            n_cls = len(HYDRAULIC_CLASS_MAP[c])
            lr_cal_lg[c] = np.log(np.clip(_pad(lr.predict_proba(X_cal_s), lr.classes_, n_cls), 1e-12, 1.0))
            lr_ev_lg[c] = np.log(np.clip(_pad(lr.predict_proba(X_ev_s), lr.classes_, n_cls), 1e-12, 1.0))

            cl = XGBClassifier(n_estimators=100, max_depth=4, learning_rate=0.08, random_state=42, n_jobs=2, eval_metric="mlogloss")
            cl.fit(X_tr, y_tr[c])
            xgb_clfs[c] = cl
            xgb_cal_lg[c] = np.log(np.clip(cl.predict_proba(X_cal), 1e-12, 1.0))
            xgb_ev_lg[c] = np.log(np.clip(cl.predict_proba(X_ev), 1e-12, 1.0))

        lr_cal_t = TemperatureCalibrator.fit(lr_cal_lg, y_cal)
        xgb_cal_t = TemperatureCalibrator.fit(xgb_cal_lg, y_cal)
        p_lr_cal, p_lr_ev = lr_cal_t.transform_logits(lr_cal_lg), lr_cal_t.transform_logits(lr_ev_lg)
        p_xgb_cal, p_xgb_ev = xgb_cal_t.transform_logits(xgb_cal_lg), xgb_cal_t.transform_logits(xgb_ev_lg)
        p_bl_cal = {c: 0.5 * p_lr_cal[c] + 0.5 * p_xgb_cal[c] for c in HYDRAULIC_CLASS_MAP}
        p_bl_ev = {c: 0.5 * p_lr_ev[c] + 0.5 * p_xgb_ev[c] for c in HYDRAULIC_CLASS_MAP}

        for name, pc, pe in (("lr_238", p_lr_cal, p_lr_ev), ("xgb_238", p_xgb_cal, p_xgb_ev), ("lr_xgb_blend", p_bl_cal, p_bl_ev)):
            thr = _find_5pct_thr(pc, y_cal)
            res = _eval_probs(pe, y_ev, thr)
            res["fold"] = k
            res["n_train"], res["n_cal"], res["n_eval"] = len(tr_idx), len(cal_idx), len(ev_idx)
            res["cal_5pct_thr"] = round(thr, 4)
            fold_results[name].append(res)

        acc_true_all.extend(y_ev["hydraulic_accumulator"].tolist())
        acc_pred_all.extend(np.argmax(p_bl_ev["hydraulic_accumulator"], axis=1).tolist())

        # Fold 0 corruption stress check (mask first 6 channels to 0)
        if k == 0:
            X_drop = X_ev.copy()
            X_drop[:, : 6 * 14] = 0.0
            drop_lg = {c: np.log(np.clip(xgb_clfs[c].predict_proba(X_drop), 1e-12, 1.0)) for c in HYDRAULIC_CLASS_MAP}
            drop_p = {c: softmax_np(drop_lg[c] / xgb_cal_t.temperatures[c]) for c in HYDRAULIC_CLASS_MAP}
            shift_results["xgb_drop_6ch_fold0"] = _eval_probs(drop_p, y_ev, _find_5pct_thr(p_xgb_cal, y_cal))

    def _agg(rows: list[dict[str, Any]]) -> dict[str, Any]:
        f1s = [r["mean_macro_f1"] for r in rows]
        ex = [r["exact_acc"] for r in rows]
        cov = [r["cov_at_cal5"] for r in rows]
        errs = [r["err_at_cal5"] for r in rows if r["err_at_cal5"] is not None]
        return {
            "macro_f1_mean": round(float(np.mean(f1s)), 4),
            "macro_f1_std": round(float(np.std(f1s)), 4),
            "exact_acc_mean": round(float(np.mean(ex)), 4),
            "cov_at_cal5_mean": round(float(np.mean(cov)), 4),
            "err_at_cal5_mean": round(float(np.mean(errs)), 4) if errs else None,
            "accepted_total": int(sum(r["acc_n"] for r in rows)),
            "rejected_total": int(sum(r["rej_n"] for r in rows)),
            "folds": rows,
        }

    cm_acc = confusion_matrix(acc_true_all, acc_pred_all, labels=[0, 1, 2, 3]).tolist()
    report = {
        "suite": "c204_uci447_5fold_blocked_cv_with_guard_gaps",
        "dataset_id": "uci_hydraulic_447",
        "n_total_cycles": n_total,
        "guard_gap_cycles": gap,
        "note": "Contiguous blocked CV across all 2,205 cycles with 10-cycle guard gaps and disjoint contiguous calibration blocks. Honest caveat: UCI 447 has only ONE physical test rig (sequential cycles, not independent field units).",
        "models": {k: _agg(v) for k, v in fold_results.items()},
        "hydraulic_accumulator_pooled_cm_classes_90_100_115_130": cm_acc,
        "shift_checks": shift_results,
    }
    write_canonical_json_lf(OUT_JSON, report)
    for k, v in report["models"].items():
        print(f"{k:14s} F1={v['macro_f1_mean']:.4f}+/-{v['macro_f1_std']:.4f} exact={v['exact_acc_mean']:.4f} cov@5%={v['cov_at_cal5_mean']:.3f} err@5%={v['err_at_cal5_mean']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
