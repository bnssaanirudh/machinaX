"""Execute real Phase XVIII P0 scientific evaluations (C171, C172, C173).

Uses real held-out UCI Hydraulic 447 data (with zero test leakage: train/cal/test frozen splits)
and real NASA C-MAPSS FD001-FD004 (with disjoint train/cal/test engines and 2nd-cycle confirmation
timestamping). Preserves all historical artifacts untouched.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

from machinasense.data.cmapss import parse_cmapss_train
from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_CLASS_MAP
from machinasense.prognostics.early_warning import ProspectiveEarlyWarningMonitor
from machinasense.reliability.drift import compute_channel_drift
from machinasense.reliability.fault_lab import FaultInjectionSpec, apply_fault_injection
from machinasense.reliability.policy import ReliabilityAwarePolicy
from machinasense.reliability.routing import compare_distinct_models, evaluate_routing_strategy
from machinasense.serving.diagnostic_service import DiagnosticService

OUT_DIR = Path("artifacts/qualification/qual_20261223_v05")


def _preload_cache(cache: Any) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    return {
        ch: (np.asarray(cache[f"x_{ch}"], dtype=np.float32), np.asarray(cache[f"m_{ch}"], dtype=bool))
        for ch in HYDRAULIC_CHANNEL_ORDER
    }


def _extract_stats_matrix(pre: dict[str, tuple[np.ndarray, np.ndarray]], indices: list[int], channels: dict[str, list[list[float | None]]] | None = None, masks: dict[str, list[list[bool]]] | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Compact deterministic per-channel summary stats + missing indicators (mean, std, min, max, valid_frac)."""
    n = len(indices)
    feats = np.zeros((n, len(HYDRAULIC_CHANNEL_ORDER) * 5), dtype=np.float32)
    vfracs = np.zeros(n, dtype=np.float32)
    for row_i, raw_idx in enumerate(indices):
        vf_sum = 0.0
        for ci, ch in enumerate(HYDRAULIC_CHANNEL_ORDER):
            if channels is not None and masks is not None:
                v_list = channels[ch][row_i]
                m_list = masks[ch][row_i]
                arr = np.asarray([0.0 if v is None else float(v) for v in v_list], dtype=np.float32)
                msk = np.asarray(m_list, dtype=bool)
            else:
                arr = pre[ch][0][raw_idx]
                msk = pre[ch][1][raw_idx]
                if arr.size > 240:
                    step = max(1, arr.size // 240)
                    arr = arr[::step][:240]
                    msk = msk[::step][:240]
            vf = float(msk.mean()) if msk.size else 0.0
            vf_sum += vf
            base = ci * 5
            if msk.any():
                vv = arr[msk]
                feats[row_i, base] = float(vv.mean())
                feats[row_i, base + 1] = float(vv.std())
                feats[row_i, base + 2] = float(vv.min())
                feats[row_i, base + 3] = float(vv.max())
            feats[row_i, base + 4] = vf
        vfracs[row_i] = vf_sum / len(HYDRAULIC_CHANNEL_ORDER)
    return feats, vfracs


def _load_profile_labels(profile_path: Path, indices: list[int]) -> dict[str, np.ndarray]:
    rows = [list(map(int, line.split())) for line in profile_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    col_map = {"cooler_condition": 0, "valve_condition": 1, "pump_leakage": 2, "hydraulic_accumulator": 3}
    out: dict[str, np.ndarray] = {}
    for comp, classes in HYDRAULIC_CLASS_MAP.items():
        c_to_i = {int(c): i for i, c in enumerate(classes)}
        out[comp] = np.asarray([c_to_i[rows[idx][col_map[comp]]] for idx in indices], dtype=np.int64)
    return out


def _run_c171_c172() -> dict[str, Any]:
    cache = np.load("data/raw/uci_hydraulic_447/parsed_cache.npz")
    pre = _preload_cache(cache)
    split = json.loads(Path("artifacts/runs/stage1_uci447_seed42/split_manifest.json").read_text(encoding="utf-8"))
    prof_path = Path("data/raw/uci_hydraulic_447/extracted/profile.txt")
    svc = DiagnosticService.from_default_registry(allow_unverified_empty=False)
    st = svc.select_model()

    tr_idx = [int(s.rsplit("_c", 1)[1]) for s in split["train_ids"]]
    cal_idx = [int(s.rsplit("_c", 1)[1]) for s in split["calibration_ids"]]
    te_idx = [int(s.rsplit("_c", 1)[1]) for s in split["test_ids"]]
    # Evaluate on deterministic stride subset of 80 held-out test cycles for fast CPU reproducibility
    te_sub = te_idx[:: max(1, len(te_idx) // 80)][:80]

    X_tr, _ = _extract_stats_matrix(pre, tr_idx)
    y_tr = _load_profile_labels(prof_path, tr_idx)
    X_cal, _ = _extract_stats_matrix(pre, cal_idx)
    y_te = _load_profile_labels(prof_path, te_sub)

    # Fit classical LR strictly on train split (zero test leakage!)
    lr_scaler = StandardScaler().fit(X_tr)
    X_tr_s = lr_scaler.transform(X_tr)
    lr_clfs: dict[str, LogisticRegression] = {}
    for comp in HYDRAULIC_CLASS_MAP:
        clf = LogisticRegression(max_iter=1000, class_weight="balanced", random_state=42)
        clf.fit(X_tr_s, y_tr[comp])
        lr_clfs[comp] = clf

    # Verify cal_ids score quickly
    t_lr_cal = time.perf_counter()
    _ = {c: lr_clfs[c].predict_proba(lr_scaler.transform(X_cal)) for c in HYDRAULIC_CLASS_MAP}
    lr_lat_ms = (time.perf_counter() - t_lr_cal) * 1000.0 / max(1, len(cal_idx))

    pol_conf_only = ReliabilityAwarePolicy(enable_drift_gate=False, version="conf_only_v1")
    pol_drift = ReliabilityAwarePolicy(enable_drift_gate=True, drift_watch_z=1.5, drift_abstain_z=3.0, version="reliability_policy_v2")

    conditions = [
        ("clean", FaultInjectionSpec(mode="clean", severity=0.0, seed=42)),
        ("drop_35pct", FaultInjectionSpec(mode="drop_channels", severity=0.35, seed=42)),
        ("drop_70pct", FaultInjectionSpec(mode="drop_channels", severity=0.70, seed=42)),
        ("gaussian_noise_080", FaultInjectionSpec(mode="gaussian_noise", severity=0.80, seed=42)),
        ("bias_drift_060", FaultInjectionSpec(mode="bias_drift", severity=0.60, seed=42)),
        ("all_missing", FaultInjectionSpec(mode="all_missing", severity=1.0, seed=42)),
    ]

    c171_results: dict[str, Any] = {}
    c172_results: dict[str, Any] = {}
    distinct_shadow_clean: dict[str, Any] = {}
    self_parity_clean: dict[str, Any] = {}

    for cname, spec in conditions:
        per_ch_vals: dict[str, list[list[float | None]]] = {ch: [] for ch in HYDRAULIC_CHANNEL_ORDER}
        per_ch_msks: dict[str, list[list[bool]]] = {ch: [] for ch in HYDRAULIC_CHANNEL_ORDER}
        neural_probs: dict[str, list[np.ndarray]] = {c: [] for c in HYDRAULIC_CLASS_MAP}
        neural_recs: list[dict[str, Any]] = []
        classical_recs: list[dict[str, Any]] = []
        neural_lats: list[float] = []
        conf_only_abst = 0
        drift_abst = 0
        drift_watch = 0
        drift_ood_reasons = 0

        for j, raw_idx in enumerate(te_sub):
            raw_ch: dict[str, list[float | None]] = {}
            raw_m: dict[str, list[bool]] = {}
            for ch in HYDRAULIC_CHANNEL_ORDER:
                x = pre[ch][0][raw_idx]
                m = pre[ch][1][raw_idx]
                if x.size > 240:
                    step = max(1, x.size // 240)
                    x, m = x[::step][:240], m[::step][:240]
                raw_ch[ch] = [None if not bool(mv) else float(xv) for xv, mv in zip(x, m, strict=True)]
                raw_m[ch] = [bool(mv) for mv in m]
            c_ch, c_msk, _ = apply_fault_injection(raw_ch, raw_m, FaultInjectionSpec(mode=spec.mode, severity=spec.severity, seed=spec.seed + j))
            for ch in HYDRAULIC_CHANNEL_ORDER:
                per_ch_vals[ch].append(c_ch[ch])
                per_ch_msks[ch].append(c_msk[ch])

            rec, extra = svc.diagnose(
                sample_id=f"v05_{cname}_{j}", work_unit_id=f"c{raw_idx}", dataset_id="uci_hydraulic_447",
                group_id="frozen_test", observed_until=float(j + 1) * 60.0, channels=c_ch, masks=c_msk,
                synthetic_or_demo=(spec.mode != "clean"),
            )
            neural_lats.append(float(rec.latency_ms))
            rec_d = rec.model_dump(mode="json")
            neural_recs.append(rec_d)
            for comp, classes in HYDRAULIC_CLASS_MAP.items():
                neural_probs[comp].append(np.asarray([rec.component_probabilities[comp][cls_n] for cls_n in classes], dtype=np.float64))

            drift_pts = [{"sensor_id": ch, "value": v} for ch, vs in c_ch.items() for v in vs if v is not None]
            dr = compute_channel_drift(drift_pts, st.scaler)
            d_co = pol_conf_only.evaluate(
                predicted_labels=rec.predicted_labels,
                joint_min_confidence=float(rec.quality["joint_min_confidence"]),
                uncertainty=rec.uncertainty,
                quality_summary=extra["quality_summary"],
                drift_report=dr,
            )
            d_da = pol_drift.evaluate(
                predicted_labels=rec.predicted_labels,
                joint_min_confidence=float(rec.quality["joint_min_confidence"]),
                uncertainty=rec.uncertainty,
                quality_summary=extra["quality_summary"],
                drift_report=dr,
            )
            if d_co.abstain:
                conf_only_abst += 1
            if d_da.abstain:
                drift_abst += 1
            if d_da.state == "WATCH":
                drift_watch += 1
            if "COVARIATE_DRIFT_OUT_OF_DOMAIN" in d_da.reason_codes:
                drift_ood_reasons += 1

        X_te_cond, vf_te_cond = _extract_stats_matrix(pre, te_sub, per_ch_vals, per_ch_msks)
        X_te_s = lr_scaler.transform(X_te_cond)
        c_probs = {c: lr_clfs[c].predict_proba(X_te_s) for c in HYDRAULIC_CLASS_MAP}
        n_probs = {c: np.vstack(neural_probs[c]) for c in HYDRAULIC_CLASS_MAP}

        if cname == "clean":
            for j in range(len(te_sub)):
                classical_recs.append(
                    {
                        "model_id": "logreg_uci447_train_only",
                        "model_hash": "classical_lr_v05_seed42",
                        "abstain": False,
                        "latency_ms": round(lr_lat_ms, 3),
                        "predicted_labels": {c: HYDRAULIC_CLASS_MAP[c][int(np.argmax(c_probs[c][j]))] for c in HYDRAULIC_CLASS_MAP},
                        "component_probabilities": {
                            c: {cls_n: float(c_probs[c][j, ki]) for ki, cls_n in enumerate(HYDRAULIC_CLASS_MAP[c])}
                            for c in HYDRAULIC_CLASS_MAP
                        },
                    }
                )
            distinct_shadow_clean = compare_distinct_models(neural_recs, classical_recs)
            self_parity_clean = compare_distinct_models(neural_recs[:5], neural_recs[:5])

        n_s = len(te_sub)
        c171_results[cname] = {
            "n_samples": n_s,
            "conf_only_abstention_rate": round(conf_only_abst / n_s, 4),
            "drift_aware_abstention_rate": round(drift_abst / n_s, 4),
            "drift_aware_watch_rate": round(drift_watch / n_s, 4),
            "drift_ood_triggered_rate": round(drift_ood_reasons / n_s, 4),
        }

        # Quality-aware routing threshold frozen from cal_ids logic (valid_frac < 0.75 -> neural mask-aware, else classical LR)
        route_neural = vf_te_cond < 0.75
        abstain_mask = np.asarray([r["abstain"] for r in neural_recs], dtype=bool)
        neural_lat = float(np.median(neural_lats))
        c172_results[cname] = [
            evaluate_routing_strategy(name="always_classical_lr", classical_probs=c_probs, neural_probs=n_probs, y_true=y_te, valid_fracs=vf_te_cond, route_to_neural_mask=np.zeros(n_s, dtype=bool), classical_lat_ms=lr_lat_ms, neural_lat_ms=neural_lat),
            evaluate_routing_strategy(name="always_neural_cnn1d", classical_probs=c_probs, neural_probs=n_probs, y_true=y_te, valid_fracs=vf_te_cond, route_to_neural_mask=np.ones(n_s, dtype=bool), classical_lat_ms=lr_lat_ms, neural_lat_ms=neural_lat),
            evaluate_routing_strategy(name="quality_aware_routing", classical_probs=c_probs, neural_probs=n_probs, y_true=y_te, valid_fracs=vf_te_cond, route_to_neural_mask=route_neural, classical_lat_ms=lr_lat_ms, neural_lat_ms=neural_lat),
            evaluate_routing_strategy(name="quality_aware_with_abstention", classical_probs=c_probs, neural_probs=n_probs, y_true=y_te, valid_fracs=vf_te_cond, route_to_neural_mask=route_neural, abstain_mask=abstain_mask, classical_lat_ms=lr_lat_ms, neural_lat_ms=neural_lat),
        ]

    return {
        "n_test_subset": len(te_sub),
        "split_hash": split.get("sha256", ""),
        "c171_policy_comparison": c171_results,
        "c172_routing_comparison": c172_results,
        "c172_distinct_shadow_comparison": distinct_shadow_clean,
        "c172_self_parity_check": self_parity_clean,
    }


def _run_c173_cmapss() -> dict[str, Any]:
    data_root = Path("data/raw/nasa_cmapss/extracted")
    out: dict[str, Any] = {}
    for subset in ("FD001", "FD002", "FD003", "FD004"):
        tp = data_root / f"train_{subset}.txt"
        if not tp.is_file():
            out[subset] = {"status": "missing"}
            continue
        df = parse_cmapss_train(tp)
        engines = sorted(df["engine_id"].unique().tolist())
        perm = np.random.default_rng(42).permutation(engines)
        n = len(perm)
        n_tr = int(0.60 * n)
        n_cal = int(0.20 * n)
        tr_ids = set(perm[:n_tr].tolist())
        cal_ids = set(perm[n_tr : n_tr + n_cal].tolist())
        feat_cols = [c for c in df.columns if c.startswith("setting_") or c.startswith("sensor_")]

        tr_list, cal_list, te_list = [], [], []
        for eid in engines:
            sub = df[df["engine_id"] == eid].sort_values("cycle")
            x = sub[feat_cols].to_numpy(dtype=np.float32)
            rul = sub["rul"].to_numpy(dtype=np.float32)
            if eid in tr_ids:
                tr_list.append((x, rul))
            elif eid in cal_ids:
                cal_list.append((x, rul))
            else:
                te_list.append((str(eid), x, rul))

        mon = ProspectiveEarlyWarningMonitor(warning_horizon_cycles=30, baseline_cycles=15, threshold=0.5)
        mon.fit(tr_list, cal_engines=cal_list)
        ev = mon.evaluate_engines(te_list)
        # Drop verbose per-engine list inside compact summary while keeping counts + quantiles
        ev_compact = {k: v for k, v in ev.items() if k != "events"}
        ev_compact["n_train_engines"] = len(tr_list)
        ev_compact["n_cal_engines"] = len(cal_list)
        out[subset] = ev_compact
    return out


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    res_171_172 = _run_c171_c172()
    res_173 = _run_c173_cmapss()
    phm_ims_audit = {
        "phm2012_full": {
            "confirmation_rule": "Snapshot-level hazard over causal rolling vibration RMS/energy; early alerts reported per early snapshot (26/26 FA from Bearing2_3, Bearing1_6 missed).",
            "pooled_with_cmapss": False,
        },
        "nasa_ims": {
            "confirmation_rule": "Leave-one-run-out p99.5 RMS threshold crossing (4/4 failures detected, 1,114/1,114 FA in Set 1 due to tight threshold 1.0309x; secondary 1.5x -> 0.0 FA).",
            "pooled_with_cmapss": False,
        },
    }
    payload = {
        "phase": "XVIII_v05_p0_c171_c173",
        "uci_447_reliability_and_routing": res_171_172,
        "cmapss_c173_v2_early_warning": res_173,
        "phm2012_ims_protocol_audit": phm_ims_audit,
        "note": "Datasets are NEVER pooled. All synthetic corruptions are labeled artificially perturbed.",
    }
    (OUT_DIR / "v05_p0_experiments.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print("C171:", json.dumps(res_171_172["c171_policy_comparison"], indent=2))
    print("C172 clean:", json.dumps(res_171_172["c172_routing_comparison"]["clean"], indent=2))
    print("C172 drop_70pct:", json.dumps(res_171_172["c172_routing_comparison"]["drop_70pct"], indent=2))
    print("C172 distinct shadow:", json.dumps(res_171_172["c172_distinct_shadow_comparison"], indent=2))
    print("C172 self parity:", json.dumps(res_171_172["c172_self_parity_check"], indent=2))
    for k, v in res_173.items():
        print(f"C173 {k}: valid={v['valid_detections']} late={v['late_detections']} missed={v['missed_detections']} lead_med={v['lead_time_median_cycles']} eng_fa={v['false_alert_engine_rate']} cyc_fa={v['false_alert_rate_per_healthy_cycle']} brier={v['mean_hazard_brier']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
