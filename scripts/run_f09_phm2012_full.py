"""Full IEEE PHM 2012 / PRONOSTIA bearing-disjoint RUL & early-warning benchmark (F09/F14/C113).

Strict zero-leakage protocol:
- Uses ONLY Learning_set (6 complete bearings) for fitting scalers, models, and warning thresholds.
- Evaluates strictly on the official 11 truncated Test_set bearings against Full_Test_Set endpoints.
- Preserves historical 55-CSV sparse run untouched.
- Never fabricates or cherry-picks scores; reports per-bearing errors, naive baselines & caveats.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler

DATA_ROOT = Path("data/raw/femto_phm2012_full/extracted/phm-ieee-2012-data-challenge-dataset-master")
CACHE_PATH = Path("data/raw/femto_phm2012_full/features_cache.npz")
OUT_JSON = Path("artifacts/qualification/qual_20261221_f01_f25/experiment_reports/phm2012_full_report.json")
RUN_DIR = Path("artifacts/runs/phase12_phm2012_full")

SNAPSHOT_DT_S = 10.0  # Official PHM2012 interval: 0.1s burst every 10s


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_acc_csv(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Parse horizontal (col 4) and vertical (col 5) acceleration handling ',' or ';' delimiters."""
    raw = path.read_text(encoding="utf-8", errors="ignore").strip()
    if not raw:
        return np.zeros(0, dtype=np.float32), np.zeros(0, dtype=np.float32)
    first_line = raw.splitlines()[0]
    delim = ";" if ";" in first_line else ","
    h_vals: list[float] = []
    v_vals: list[float] = []
    for line in raw.splitlines():
        parts = line.split(delim)
        if len(parts) >= 6:
            try:
                h_vals.append(float(parts[4]))
                v_vals.append(float(parts[5]))
            except ValueError:
                continue
    return np.asarray(h_vals, dtype=np.float32), np.asarray(v_vals, dtype=np.float32)


def _channel_feats(sig: np.ndarray) -> list[float]:
    if sig.size < 16:
        return [0.0] * 9
    x = sig.astype(np.float64)
    x = x - np.mean(x)
    rms = float(np.sqrt(np.mean(x * x)) + 1e-12)
    ptp = float(np.ptp(x))
    crest = float(np.max(np.abs(x)) / rms)
    std = float(np.std(x) + 1e-12)
    kurt = float(np.mean((x / std) ** 4))
    spec = np.abs(np.fft.rfft(x)) ** 2
    n_b = 4
    edges = np.linspace(0, spec.size, n_b + 1, dtype=int)
    tot = float(np.sum(spec) + 1e-12)
    bands = [float(np.log1p(np.sum(spec[edges[i]:edges[i + 1]]) / tot * 100.0)) for i in range(n_b)]
    mav = float(np.mean(np.abs(x)))
    return [rms, ptp, crest, kurt, mav, *bands]


def _extract_bearing_series(bdir: Path) -> tuple[np.ndarray, dict[str, Any]]:
    csvs = sorted(bdir.glob("acc_*.csv"))
    rows = []
    for p in csvs:
        h, v = _parse_acc_csv(p)
        rows.append(_channel_feats(h) + _channel_feats(v))
    arr = np.asarray(rows, dtype=np.float32)  # (T, 18)
    meta = {
        "n_csvs": len(csvs),
        "first_csv": csvs[0].name if csvs else "",
        "last_csv": csvs[-1].name if csvs else "",
        "first_sha256_prefix": _sha256_file(csvs[0])[:16] if csvs else "",
        "last_sha256_prefix": _sha256_file(csvs[-1])[:16] if csvs else "",
    }
    return arr, meta


def _build_causal_features(raw_feats: np.ndarray, condition: int) -> np.ndarray:
    """Append strictly causal RMS trend ratio vs own initial 20-snapshot baseline + elapsed time."""
    t_len = raw_feats.shape[0]
    h_rms = raw_feats[:, 0]
    v_rms = raw_feats[:, 9]
    n_base = min(max(5, int(t_len * 0.05)), 20)
    # Causal baseline computed from prefix up to min(t, n_base) so zero lookahead!
    h_ratio = np.empty(t_len, dtype=np.float32)
    v_ratio = np.empty(t_len, dtype=np.float32)
    h_ema = np.empty(t_len, dtype=np.float32)
    v_ema = np.empty(t_len, dtype=np.float32)
    alpha = 0.08
    for i in range(t_len):
        b_end = min(i + 1, n_base)
        hb = float(np.median(h_rms[:b_end]) + 1e-6)
        vb = float(np.median(v_rms[:b_end]) + 1e-6)
        h_ratio[i] = float(h_rms[i] / hb)
        v_ratio[i] = float(v_rms[i] / vb)
        if i == 0:
            h_ema[i] = h_rms[i]
            v_ema[i] = v_rms[i]
        else:
            h_ema[i] = alpha * h_rms[i] + (1.0 - alpha) * h_ema[i - 1]
            v_ema[i] = alpha * v_rms[i] + (1.0 - alpha) * v_ema[i - 1]
    elapsed_s = np.arange(1, t_len + 1, dtype=np.float32) * SNAPSHOT_DT_S
    cond_col = np.full(t_len, float(condition), dtype=np.float32)
    return np.column_stack([
        raw_feats,
        h_ratio, v_ratio,
        h_ema, v_ema,
        elapsed_s / 1000.0,
        cond_col,
    ])  # (T, 24)


def _phm2012_score(actual_s: list[float], pred_s: list[float]) -> tuple[float, list[float]]:
    """Official IEEE PHM 2012 asymmetric score (Er = 100*(Act-Pred)/Act)."""
    a_list: list[float] = []
    for act, pred in zip(actual_s, pred_s, strict=True):
        er = 100.0 * (act - pred) / max(act, 1e-9)
        if er <= 0.0:
            # Late (dangerous) over-prediction: steeper penalty denominator 5
            a_i = math.exp(-math.log(0.5) * (er / 5.0))
        else:
            # Early conservative prediction: denominator 20
            a_i = math.exp(math.log(0.5) * (er / 20.0))
        a_list.append(float(min(max(a_i, 0.0), 1.0)))
    return float(np.mean(a_list)), a_list


def _load_or_extract() -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    meta_p = CACHE_PATH.with_suffix(".meta.json")
    if CACHE_PATH.exists() and meta_p.exists():
        z = np.load(CACHE_PATH)
        return {k: z[k] for k in z.files}, json.loads(meta_p.read_text(encoding="utf-8"))

    arrays: dict[str, np.ndarray] = {}
    meta: dict[str, Any] = {"Learning_set": {}, "Test_set_counts": {}, "Full_Test_Set": {}}
    for bdir in sorted((DATA_ROOT / "Learning_set").iterdir()):
        if bdir.is_dir():
            arr, bm = _extract_bearing_series(bdir)
            arrays[f"learn__{bdir.name}"] = arr
            meta["Learning_set"][bdir.name] = bm
            print(f"Extracted Learning_set/{bdir.name}: {arr.shape}", flush=True)
    for bdir in sorted((DATA_ROOT / "Full_Test_Set").iterdir()):
        if bdir.is_dir():
            arr, bm = _extract_bearing_series(bdir)
            arrays[f"fulltest__{bdir.name}"] = arr
            meta["Full_Test_Set"][bdir.name] = bm
            trunc_csvs = list((DATA_ROOT / "Test_set" / bdir.name).glob("acc_*.csv"))
            meta["Test_set_counts"][bdir.name] = len(trunc_csvs)
            print(f"Extracted Full_Test_Set/{bdir.name}: full={arr.shape[0]} trunc={len(trunc_csvs)}", flush=True)
    np.savez_compressed(CACHE_PATH, **arrays)
    meta_p.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return arrays, meta


def main() -> int:
    arrays, meta = _load_or_extract()
    learn_names = sorted(meta["Learning_set"].keys())
    test_names = sorted(meta["Full_Test_Set"].keys())

    # Strict bearing-disjoint check
    assert set(learn_names).isdisjoint(set(test_names))

    # Build train matrix strictly from Learning_set (6 bearings)
    x_tr_list, y_tr_list = [], []
    learn_total_s = []
    for name in learn_names:
        cond = int(name.replace("Bearing", "").split("_")[0])
        raw = arrays[f"learn__{name}"]
        feat = _build_causal_features(raw, cond)
        t_len = feat.shape[0]
        # Remaining life fraction & exact seconds
        rul_s = np.arange(t_len - 1, -1, -1, dtype=np.float32) * SNAPSHOT_DT_S
        x_tr_list.append(feat)
        y_tr_list.append(rul_s)
        learn_total_s.append(float(t_len * SNAPSHOT_DT_S))

    x_tr = np.vstack(x_tr_list)
    y_tr = np.concatenate(y_tr_list)
    scaler = StandardScaler().fit(x_tr)
    x_tr_s = scaler.transform(x_tr)

    # Test evaluation strictly at the official truncation point of each of the 11 test bearings
    x_te_list = []
    act_rul_s: list[float] = []
    elapsed_te_s: list[float] = []
    for name in test_names:
        cond = int(name.replace("Bearing", "").split("_")[0])
        n_trunc = int(meta["Test_set_counts"][name])
        raw_full = arrays[f"fulltest__{name}"]
        n_full = int(raw_full.shape[0])
        feat_trunc = _build_causal_features(raw_full[:n_trunc], cond)
        x_te_list.append(feat_trunc[-1])  # strictly last observed snapshot at truncation!
        act_rul_s.append(float((n_full - n_trunc) * SNAPSHOT_DT_S))
        elapsed_te_s.append(float(n_trunc * SNAPSHOT_DT_S))

    x_te_s = scaler.transform(np.asarray(x_te_list, dtype=np.float32))

    # Naive baselines strictly from Learning_set
    med_life_s = float(np.median(learn_total_s))
    mean_rul_s = float(np.mean(y_tr))
    preds_map: dict[str, list[float]] = {
        "naive_const_train_mean_rul": [max(0.0, mean_rul_s) for _ in test_names],
        "naive_median_life_minus_elapsed": [max(60.0, med_life_s - el) for el in elapsed_te_s],
    }

    # 3-seed ML models (17, 42, 88)
    model_results: dict[str, Any] = {}
    for mname in ("ridge", "random_forest", "hist_gbr"):
        seed_preds = []
        seed_scores = []
        for seed in (17, 42, 88):
            if mname == "ridge":
                mdl: Any = Ridge(alpha=10.0)
            elif mname == "random_forest":
                mdl = RandomForestRegressor(n_estimators=120, max_depth=8, min_samples_leaf=8, random_state=seed, n_jobs=-1)
            else:
                mdl = HistGradientBoostingRegressor(max_iter=150, max_depth=5, learning_rate=0.05, random_state=seed)
            mdl.fit(x_tr_s, y_tr)
            pr = [float(max(0.0, p)) for p in mdl.predict(x_te_s)]
            sc, _ = _phm2012_score(act_rul_s, pr)
            seed_preds.append(pr)
            seed_scores.append(sc)
        mean_pr = list(np.mean(np.asarray(seed_preds), axis=0))
        preds_map[mname] = mean_pr
        model_results[mname] = {
            "seed_phm2012_scores": [round(s, 4) for s in seed_scores],
            "seed_score_mean": round(float(np.mean(seed_scores)), 4),
            "seed_score_std": round(float(np.std(seed_scores)), 4),
        }

    # Summaries + per-bearing predictions
    metrics: dict[str, Any] = {}
    per_bearing: dict[str, Any] = {}
    for mname, pr in preds_map.items():
        err = np.asarray(pr) - np.asarray(act_rul_s)
        mae = float(np.mean(np.abs(err)))
        rmse = float(np.sqrt(np.mean(err ** 2)))
        med_ae = float(np.median(np.abs(err)))
        phm_sc, a_list = _phm2012_score(act_rul_s, pr)
        metrics[mname] = {
            "mae_s": round(mae, 1),
            "rmse_s": round(rmse, 1),
            "median_abs_err_s": round(med_ae, 1),
            "phm2012_asymmetric_score": round(phm_sc, 4),
        }
        if mname in model_results:
            metrics[mname].update(model_results[mname])
        per_bearing[mname] = [
            {
                "bearing": nm,
                "elapsed_s": round(el, 1),
                "actual_rul_s": round(a, 1),
                "pred_rul_s": round(p, 1),
                "error_s": round(p - a, 1),
                "a_i": round(ai, 4),
            }
            for nm, el, a, p, ai in zip(test_names, elapsed_te_s, act_rul_s, pr, a_list, strict=True)
        ]

    # Causal early-warning check on Full_Test_Set using ONLY Learning_set-calibrated RMS-ratio threshold
    # Healthy prefix = first 50% of Learning_set bearings; pick 99.5th percentile of max(h_ratio, v_ratio)
    train_ratios = []
    for name in learn_names:
        cond = int(name.replace("Bearing", "").split("_")[0])
        feat = _build_causal_features(arrays[f"learn__{name}"], cond)
        half = max(10, feat.shape[0] // 2)
        train_ratios.append(np.maximum(feat[:half, 18], feat[:half, 19]))
    ew_thresh = float(np.percentile(np.concatenate(train_ratios), 99.5))

    ew_rows = []
    fa_total = 0
    healthy_total = 0
    detected = 0
    lead_times_s = []
    for name in test_names:
        cond = int(name.replace("Bearing", "").split("_")[0])
        feat = _build_causal_features(arrays[f"fulltest__{name}"], cond)
        score = np.maximum(feat[:, 18], feat[:, 19])
        # Persistence = 3 consecutive snapshots above threshold
        alarm_idx = None
        for i in range(2, len(score)):
            if score[i] > ew_thresh and score[i - 1] > ew_thresh and score[i - 2] > ew_thresh:
                alarm_idx = i
                break
        early_end = max(10, len(score) // 2)
        fa = sum(1 for i in range(2, early_end) if score[i] > ew_thresh and score[i - 1] > ew_thresh and score[i - 2] > ew_thresh)
        fa_total += fa
        healthy_total += max(1, early_end - 2)
        if alarm_idx is not None:
            detected += 1
            lead_s = float((len(score) - 1 - alarm_idx) * SNAPSHOT_DT_S)
            lead_times_s.append(lead_s)
        else:
            lead_s = -1.0
        ew_rows.append({"bearing": name, "n_snapshots": int(len(score)), "alarm_idx": alarm_idx, "lead_time_s": round(lead_s, 1), "early_fa_snapshots": fa})

    report = {
        "ticket": "F09_C113_F14_phm2012_full",
        "dataset_id": "femto_phm2012_full_mirror",
        "acquisition_type": "real_lab_rig",
        "train_bearings": learn_names,
        "test_bearings": test_names,
        "bearing_disjoint_verified": True,
        "train_snapshots_total": int(x_tr.shape[0]),
        "test_truncation_points": len(test_names),
        "train_median_life_s": round(med_life_s, 1),
        "metrics_official_11_test_bearings": metrics,
        "per_bearing_predictions": per_bearing,
        "causal_early_warning": {
            "threshold_from_learning_set_p99_5": round(ew_thresh, 4),
            "persistence_snapshots": 3,
            "detection_rate": round(detected / len(test_names), 4),
            "median_lead_time_s": round(float(np.median(lead_times_s)), 1) if lead_times_s else 0.0,
            "false_alert_rate_per_early_snapshot": round(fa_total / max(healthy_total, 1), 4),
            "per_bearing": ew_rows,
        },
        "caveats": [
            "Downloaded from public GitHub mirror (wkzs111/phm-ieee-2012-data-challenge-dataset); original femto-st.fr URL retired; cite Nectoux et al. 2012.",
            "Only 6 Learning_set bearings exist in official PHM2012; cross-condition generalization variance is inherently high.",
            "PHM2012 asymmetric score formula: Er=100*(Act-Pred)/Act; A_i=exp(-ln(0.5)*Er/5) if Er<=0 else exp(ln(0.5)*Er/20); mean(A_i). Higher is better (max 1.0).",
            "Historical 55-CSV sparse run preserved untouched under artifacts/runs/phase12_research/.",
        ],
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (RUN_DIR / "phm2012_full_summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"metrics": metrics, "early_warning": {k: v for k, v in report["causal_early_warning"].items() if k != "per_bearing"}}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
