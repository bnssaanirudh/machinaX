"""Stage VIII decision reliability, shift detection, FSM, sequential alerts, & red-team runner (C71-C80)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from fastapi.testclient import TestClient

from machinasense.calibration.conformal import SplitConformalCalibrator
from machinasense.calibration.selective import SelectivePolicy
from machinasense.data.hydraulic_cache import load_hydraulic_cached
from machinasense.data.hydraulic_spec import (
    HYDRAULIC_CHANNEL_ORDER,
    HYDRAULIC_CHANNELS,
    HYDRAULIC_CLASS_MAP,
    HYDRAULIC_COMPONENTS,
)
from machinasense.data.splits import load_split_manifest
from machinasense.evaluation.stats_audit import group_coverage_qualification
from machinasense.features.preprocess import (
    ChannelScaler,
    TabularPreprocessor,
    extract_statistical_features,
)
from machinasense.features.quality import QualityMonitor
from machinasense.hashing import sha256_file
from machinasense.models.classical import MultiComponentClassicalModel
from machinasense.models.cnn1d import CompactCNN1D
from machinasense.models.losses import encode_targets
from machinasense.robustness.drift import FeatureShiftDetector
from machinasense.robustness.state_machine import (
    AdvisorySignals,
    AdvisoryState,
    DriftAdvisoryStateMachine,
)
from machinasense.serving.alerts import AlertPolicy
from machinasense.serving.api import LoadedModelState, create_app
from machinasense.storage.sqlite_audit import SQLiteAuditStore


def run_stage8_pipeline(
    data_dir: Path,
    split_manifest_path: Path,
    output_dir: Path,
    *,
    seed: int = 42,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    ds = load_hydraulic_cached(data_dir, block_size=20)
    split = load_split_manifest(split_manifest_path)
    sid_to_idx = {sid: i for i, sid in enumerate(ds.sample_ids)}
    idx_map = {
        s: [sid_to_idx[sid] for sid in getattr(split, f"{s}_ids")]
        for s in ("train", "validation", "calibration", "test")
    }
    scaler = ChannelScaler.fit(
        ds.channel_arrays, ds.channel_masks, idx_map["train"], split.train_ids, HYDRAULIC_CHANNEL_ORDER
    )
    sc_arr, sc_msk = scaler.transform_channels(ds.channel_arrays, ds.channel_masks)
    qmon = QualityMonitor.fit_from_train(
        ds.channel_arrays, ds.channel_masks, idx_map["train"], HYDRAULIC_CHANNEL_ORDER
    )
    feats = {}
    fnames: list[str] = []
    for s_name, idxs in idx_map.items():
        feats[s_name], fnames = extract_statistical_features(sc_arr, sc_msk, HYDRAULIC_CHANNEL_ORDER, idxs)
    prep = TabularPreprocessor.fit(feats["train"], fnames, split.train_ids)
    X_tab = {s: prep.transform(feats[s]) for s in feats}

    y_raw = {
        s: {c: ds.targets.loc[getattr(split, f"{s}_ids"), c].astype(str).tolist() for c in HYDRAULIC_COMPONENTS}
        for s in ("train", "validation", "calibration", "test")
    }
    y_enc = {
        s: encode_targets({c: list(v) for c, v in y_raw[s].items()}, HYDRAULIC_CLASS_MAP)
        for s in ("train", "validation", "calibration", "test")
    }

    # Reference classical LR model on real UCI 447
    lr = MultiComponentClassicalModel("logistic_regression", HYDRAULIC_CLASS_MAP, seed=seed)
    lr.fit_select(X_tab["train"], y_raw["train"], X_tab["validation"], y_raw["validation"])
    cal_probs = lr.predict_proba(X_tab["calibration"])
    te_probs = lr.predict_proba(X_tab["test"])
    _, q_cal = qmon.score_batch(ds.channel_arrays, ds.channel_masks, idx_map["calibration"])
    _, q_te = qmon.score_batch(ds.channel_arrays, ds.channel_masks, idx_map["test"])

    # C71 Formal selective-risk threshold sensitivity sweep (calibration-only!)
    c71_sweep = {}
    for target_r in (0.02, 0.05, 0.10):
        pol, info = SelectivePolicy.tune_on_calibration(
            cal_probs, y_enc["calibration"], q_cal, target_risk=target_r, min_coverage=0.3
        )
        # Apply frozen cal threshold to test
        exact_corr = np.ones(len(split.test_ids), dtype=bool)
        acc = np.zeros(len(split.test_ids), dtype=bool)
        for c in HYDRAULIC_COMPONENTS:
            exact_corr &= np.argmax(te_probs[c], axis=1) == y_enc["test"][c]
        for i in range(len(split.test_ids)):
            pmap = {c: {cls: float(te_probs[c][i, j]) for j, cls in enumerate(HYDRAULIC_CLASS_MAP[c])} for c in HYDRAULIC_COMPONENTS}
            ab, _, _ = pol.decide(pmap, q_te[i])
            acc[i] = not ab
        c71_sweep[f"target_risk_{target_r}"] = {
            "cal_info": info,
            "test_coverage": float(acc.mean()),
            "test_accepted_exact_error": float(1.0 - exact_corr[acc].mean()) if acc.any() else None,
            "test_n_accepted": int(acc.sum()),
            "test_n_abstained": int((~acc).sum()),
        }

    # C72 Group-aware conformal coverage qualification
    sc = SplitConformalCalibrator.fit(cal_probs, y_enc["calibration"], HYDRAULIC_CLASS_MAP, alpha=0.1)
    psets = sc.predict_sets(te_probs)
    te_gids = [split.group_assignments[s] for s in split.test_ids]
    c72_group_uq = {}
    for c in HYDRAULIC_COMPONENTS:
        cov_flags = np.array(
            [1.0 if y_raw["test"][c][i] in psets[c][i] else 0.0 for i in range(len(split.test_ids))]
        )
        c72_group_uq[c] = group_coverage_qualification(cov_flags, te_gids, min_group_support=10)

    # C73 Shift detector evaluation (in-dist test windows vs artificial +2.5 sigma shift!)
    det = FeatureShiftDetector.fit(X_tab["train"], X_tab["calibration"], false_alarm_quantile=0.95)
    te_wins_clean = [X_tab["test"][i : i + 20] for i in range(0, min(100, len(X_tab["test"])), 20)]
    te_wins_shifted = [X_tab["test"][i : i + 20] + 2.5 for i in range(0, min(100, len(X_tab["test"])), 20)]
    c73_shift = det.evaluate_delay_and_power(te_wins_clean + te_wins_shifted, shift_start_idx=len(te_wins_clean))
    c73_shift["artificial_shift_label"] = True

    # C74 Drift-aware advisory FSM trace verification
    fsm = DriftAdvisoryStateMachine(recovery_cycles_required=2, degraded_cycles_required=2)
    trace = [
        fsm.step(AdvisorySignals(True, False, False, False)).value,
        fsm.step(AdvisorySignals(True, False, True, False)).value,
        fsm.step(AdvisorySignals(True, False, True, False)).value,
        fsm.step(AdvisorySignals(False, True, False, True)).value,
        fsm.step(AdvisorySignals(True, False, False, False, evidence_stale=True)).value,
        fsm.step(AdvisorySignals(True, False, False, False)).value,
        fsm.step(AdvisorySignals(True, False, False, False)).value,
    ]
    c74_fsm = {
        "states_visited": sorted(set(trace)),
        "all_5_states_reached": set(trace) == {s.value for s in AdvisoryState},
        "trace": trace,
        "auto_retrain": False,
        "actuation": False,
    }

    # C77 Sequential advisory policy: pointwise vs persistence/hysteresis on ordered test sequence
    seq_rows = []
    for i, sid in enumerate(split.test_ids):
        seq_rows.append(
            {
                "sample_id": sid,
                "y_true": {c: y_raw["test"][c][i] for c in HYDRAULIC_COMPONENTS},
                "y_pred": {c: HYDRAULIC_CLASS_MAP[c][int(np.argmax(te_probs[c][i]))] for c in HYDRAULIC_COMPONENTS},
                "abstain": False,
            }
        )
    pw_res = AlertPolicy(enter_persistence=1, exit_persistence=1, debounce_cycles=0).evaluate_sequence(
        seq_rows, elapsed_hours=len(seq_rows) / 60.0
    )
    pers_res = AlertPolicy(enter_persistence=3, exit_persistence=2, debounce_cycles=2).evaluate_sequence(
        seq_rows, elapsed_hours=len(seq_rows) / 60.0
    )
    c77_seq = {
        "pointwise": {k: pw_res[k] for k in ("total_alerts_raised", "false_alerts_on_optimal", "false_alerts_per_cycle", "mean_transition_delay_cycles")},
        "persistence_3_2": {k: pers_res[k] for k in ("total_alerts_raised", "false_alerts_on_optimal", "false_alerts_per_cycle", "mean_transition_delay_cycles")},
        "early_warning_claim": False,
    }

    # C78 Feedback separation check in fresh SQLite store
    audit_db = output_dir / "stage8_audit.db"
    if audit_db.exists():
        audit_db.unlink()
    store = SQLiteAuditStore(audit_db)
    fb1 = store.record_feedback(feedback_key="k1", event_key="ev_demo", model_id="lr", model_version="1.0", disposition="confirmed", operator_role="operator")
    fb2 = store.record_feedback(feedback_key="k1", event_key="ev_demo", model_id="lr", model_version="1.0", disposition="confirmed", operator_role="operator")
    fb3 = store.record_feedback(feedback_key="k2", event_key="ev_demo", model_id="lr", model_version="1.0", disposition="rejected", operator_role="operator")
    store.close()
    c78_fb = {"first": fb1, "duplicate": fb2, "contradiction": fb3, "mutates_frozen_evidence": False}

    # C79 Failure-mode red-team matrix
    empty_app = create_app(models={}, auth_mode="local_only")
    empty_client = TestClient(empty_app)
    dummy_state = LoadedModelState(
        "rt_model", "rt_hash_0001", CompactCNN1D(17, HYDRAULIC_CLASS_MAP, hidden_dim=16), scaler, target_len=30
    )
    ok_app = create_app(models={"rt_model": dummy_state}, auth_mode="local_only", max_body_bytes=50_000)
    ok_client = TestClient(ok_app)
    all_miss_payload = {
        "sample_id": "rt_miss",
        "dataset_id": "uci_hydraulic_447",
        "observed_until": 60.0,
        "channels": {ch: [None] * 10 for ch in HYDRAULIC_CHANNEL_ORDER},
        "sampling_rates": {ch: HYDRAULIC_CHANNELS[ch].sampling_rate_hz for ch in HYDRAULIC_CHANNEL_ORDER},
        "units": {ch: HYDRAULIC_CHANNELS[ch].unit for ch in HYDRAULIC_CHANNEL_ORDER},
    }
    r_miss = ok_client.post("/v1/diagnose", json=all_miss_payload)
    r_nan = ok_client.post(
        "/v1/diagnose",
        content='{"sample_id":"x","observed_until":1.0,"channels":{"PS1":[NaN]},"sampling_rates":{"PS1":1},"units":{"PS1":"bar"}}',
        headers={"content-type": "application/json"},
    )
    r_oversize = ok_client.post(
        "/v1/diagnose",
        content="{" + (" " * 60_000) + "}",
        headers={"content-type": "application/json"},
    )
    red_team = [
        {"incident_id": "RT-01", "fault": "no_model_loaded", "http_status": empty_client.get("/ready").status_code, "safe": empty_client.get("/ready").status_code == 503},
        {"incident_id": "RT-02", "fault": "all_sensors_missing", "http_status": r_miss.status_code, "abstain": r_miss.json().get("abstain"), "safe": bool(r_miss.json().get("abstain") is True)},
        {"incident_id": "RT-03", "fault": "nan_payload_injection", "http_status": r_nan.status_code, "safe": r_nan.status_code in {400, 422}},
        {"incident_id": "RT-04", "fault": "oversized_payload", "http_status": r_oversize.status_code, "safe": r_oversize.status_code == 413},
        {"incident_id": "RT-05", "fault": "stale_evidence_fsm", "fsm_state": trace[4], "safe": trace[4] == "UNKNOWN"},
    ]

    summary = {
        "stage": "stage8_decision_reliability",
        "dataset_id": ds.manifest.source_id,
        "acquisition_type": ds.manifest.acquisition_type.value,
        "split_hash": split.sha256,
        "generated_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "C71_selective_sensitivity": c71_sweep,
        "C72_group_coverage": c72_group_uq,
        "C73_shift_detector": c73_shift,
        "C74_fsm": c74_fsm,
        "C77_sequential_advisory": c77_seq,
        "C78_feedback": c78_fb,
        "C79_red_team_matrix": red_team,
        "all_red_team_safe": all(item["safe"] for item in red_team),
        "caveat": "Passed lab reliability gate does NOT certify safety or industrial production readiness.",
    }
    out_path = output_dir / "stage8_summary.json"
    out_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    summary["summary_sha256"] = sha256_file(out_path)
    return summary
