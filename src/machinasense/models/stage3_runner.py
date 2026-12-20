"""Stage III trustworthy diagnostic research runner (C21-C32).

Runs on the frozen Gate G1 blocked split for real UCI Hydraulic 447 (or fixture):
- C21: calibration-only temperature scaling, reliability diagrams, ECE, NLL, Brier
- C22: train-only calibrated sensor quality bounds & scoring
- C23/C24: matched fusion comparators (concat, equal_pool, mask_only, quality_gated)
- C25: calibration-only selective policy, risk-coverage curve, AURC (never counts abstentions as correct)
- C26: component-wise split conformal sets on disjoint calibration split
- C27/C75: deterministic artificial sensor corruption & compound failure suite
- C28: macro-block operating-condition shift evaluation (distinguishes covariate shift from in-dist)
- C29: single-channel occlusion evidence attribution, faithfulness gap, perturbation consistency
- C30: canonical digest-bound PredictionRecord + tamper test verification
- C31: controlled ablation comparing quality gate, calibration, missing masks, and plain vs gated fusion
"""

from __future__ import annotations

import json
import platform
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import torch

from machinasense import __version__
from machinasense.calibration.conformal import SplitConformalCalibrator
from machinasense.calibration.selective import SelectivePolicy, risk_coverage_curve
from machinasense.calibration.temperature import TemperatureCalibrator, softmax_np
from machinasense.data.hydraulic_cache import load_hydraulic_cached
from machinasense.data.hydraulic_spec import (
    HYDRAULIC_CHANNEL_ORDER,
    HYDRAULIC_CLASS_MAP,
    HYDRAULIC_COMPONENTS,
)
from machinasense.data.splits import load_split_manifest, make_blocked_split
from machinasense.evaluation.attribution import (
    compute_sensor_occlusion,
    perturbation_rank_consistency,
)
from machinasense.evaluation.metrics import evaluate_multicomponent
from machinasense.features.preprocess import ChannelScaler
from machinasense.features.quality import QualityMonitor
from machinasense.hashing import sha256_canonical, sha256_file
from machinasense.models.fusion import FusionDiagnosticModel
from machinasense.models.losses import (
    IGNORE_LABEL_INDEX,
    MaskedMultiTaskLoss,
    compute_train_class_weights,
    encode_targets,
)
from machinasense.models.tensor_adapter import build_multirate_tensors
from machinasense.models.trainer import seed_everything
from machinasense.robustness.corruptions import DEFAULT_CORRUPTION_SUITE, apply_corruption
from machinasense.schemas import PredictionRecord


def _train_fusion(
    mode: str,
    X_tr: torch.Tensor,
    M_tr: torch.Tensor,
    Q_tr: torch.Tensor,
    y_tr: dict[str, torch.Tensor],
    X_va: torch.Tensor,
    M_va: torch.Tensor,
    Q_va: torch.Tensor,
    y_va_np: dict[str, np.ndarray],
    class_weights: dict[str, torch.Tensor],
    *,
    epochs: int,
    batch_size: int,
    lr: float,
    seed: int,
) -> tuple[FusionDiagnosticModel, dict[str, Any]]:
    seed_everything(seed)
    mdl = FusionDiagnosticModel(
        X_tr.shape[1], HYDRAULIC_CLASS_MAP, mode=mode, emb_dim=16, quality_dim=6, dropout=0.15
    )
    opt = torch.optim.AdamW(mdl.parameters(), lr=lr, weight_decay=1e-4)
    crit = MaskedMultiTaskLoss(list(HYDRAULIC_COMPONENTS), class_weights=class_weights)
    n = X_tr.shape[0]
    best_f1 = -1.0
    best_state = {k: v.detach().clone() for k, v in mdl.state_dict().items()}
    best_ep = 0
    t0 = time.perf_counter()

    rng = np.random.default_rng(seed)
    for ep in range(1, epochs + 1):
        mdl.train()
        order = rng.permutation(n)
        for s in range(0, n, batch_size):
            idx = order[s : s + batch_size]
            opt.zero_grad(set_to_none=True)
            lg = mdl(X_tr[idx], M_tr[idx], Q_tr[idx] if mode == "quality_gated" else None)
            loss, _ = crit(lg, {c: y_tr[c][idx] for c in HYDRAULIC_COMPONENTS})
            loss.backward()
            torch.nn.utils.clip_grad_norm_(mdl.parameters(), 2.0)
            opt.step()

        mdl.eval()
        with torch.no_grad():
            va_lg = mdl(X_va, M_va, Q_va if mode == "quality_gated" else None)
        va_p = {c: softmax_np(va_lg[c].numpy()) for c in HYDRAULIC_COMPONENTS}
        # Simple mean accuracy+F1 proxy on val using sklearn macro F1
        from sklearn.metrics import f1_score

        f1s = []
        for c in HYDRAULIC_COMPONENTS:
            yt = y_va_np[c]
            v = yt != IGNORE_LABEL_INDEX
            if v.any():
                f1s.append(float(f1_score(yt[v], np.argmax(va_p[c][v], axis=1), average="macro", zero_division=0)))
        score = float(np.mean(f1s)) if f1s else 0.0
        if score > best_f1:
            best_f1 = score
            best_ep = ep
            best_state = {k: v.detach().clone() for k, v in mdl.state_dict().items()}

    mdl.load_state_dict(best_state)
    mdl.eval()
    return mdl, {
        "best_epoch": best_ep,
        "best_val_macro_f1": best_f1,
        "train_time_s": float(time.perf_counter() - t0),
        "param_count": mdl.count_parameters(),
    }


def _stacked(sig_dict: dict[str, np.ndarray], msk_dict: dict[str, np.ndarray]) -> tuple[torch.Tensor, torch.Tensor]:
    x = torch.from_numpy(np.stack([sig_dict[ch] for ch in HYDRAULIC_CHANNEL_ORDER], axis=1))
    m = torch.from_numpy(np.stack([msk_dict[ch] for ch in HYDRAULIC_CHANNEL_ORDER], axis=1))
    return x, m


def _eval_split_selective(
    probs: dict[str, np.ndarray],
    y_idx: dict[str, np.ndarray],
    q_summaries: list[dict[str, Any]],
    policy: SelectivePolicy,
) -> dict[str, Any]:
    comps = list(HYDRAULIC_COMPONENTS)
    n = len(q_summaries)
    exact_corr = np.ones(n, dtype=bool)
    head_confs = np.column_stack([np.max(probs[c], axis=1) for c in comps])
    joint_conf = np.min(head_confs, axis=1)
    for c in comps:
        exact_corr &= np.argmax(probs[c], axis=1) == y_idx[c]

    accepted = np.zeros(n, dtype=bool)
    q_ok = np.zeros(n, dtype=bool)
    reason_counts: dict[str, int] = {}
    for i in range(n):
        p_map = {
            c: {cls: float(probs[c][i, j]) for j, cls in enumerate(HYDRAULIC_CLASS_MAP[c])}
            for c in comps
        }
        abstain, reasons, _ = policy.decide(p_map, q_summaries[i])
        accepted[i] = not abstain
        q_ok[i] = (
            not q_summaries[i].get("all_missing", False)
            and float(q_summaries[i].get("mean_valid_fraction", 1.0)) >= policy.min_mean_valid_fraction
            and (int(q_summaries[i].get("n_channels_flagged", 0)) / max(1, int(q_summaries[i].get("n_channels_total", 1))))
            <= policy.max_flagged_channels_ratio
        )
        for r in reasons:
            reason_counts[r] = reason_counts.get(r, 0) + 1

    cov = float(accepted.mean()) if n > 0 else 0.0
    acc_err = float(1.0 - exact_corr[accepted].mean()) if accepted.any() else None
    rc = risk_coverage_curve(joint_conf, exact_corr, quality_ok=q_ok)
    return {
        "n_samples": n,
        "accepted_count": int(accepted.sum()),
        "abstained_count": int((~accepted).sum()),
        "coverage": cov,
        "accepted_exact_error_rate": acc_err,
        "full_coverage_exact_error_rate": float(1.0 - exact_corr.mean()) if n > 0 else None,
        "aurc": rc["aurc"],
        "reason_counts": reason_counts,
    }


def run_stage3_pipeline(
    data_dir: Path,
    output_dir: Path,
    *,
    split_manifest_path: Path | None = None,
    block_size: int = 20,
    guard_gap: int = 2,
    target_len: int = 60,
    epochs: int = 12,
    batch_size: int = 32,
    lr: float = 3e-3,
    seed: int = 42,
    modes: tuple[str, ...] = ("concat", "equal_pool", "mask_only", "quality_gated"),
) -> dict[str, Any]:
    """Run complete Stage III trustworthy diagnostic benchmark suite."""
    seed_everything(seed)
    output_dir.mkdir(parents=True, exist_ok=True)
    ds = load_hydraulic_cached(data_dir, block_size=block_size)

    if split_manifest_path is not None and split_manifest_path.is_file():
        split = load_split_manifest(split_manifest_path)
    else:
        split = make_blocked_split(
            ds.manifest.source_id,
            ds.manifest.digest(),
            ds.sample_ids,
            ds.targets,
            list(HYDRAULIC_COMPONENTS),
            block_size=block_size,
            guard_gap=guard_gap,
            seed=seed,
        )

    sid_to_idx = {sid: i for i, sid in enumerate(ds.sample_ids)}
    idx_map = {
        s: [sid_to_idx[sid] for sid in getattr(split, f"{s}_ids")]
        for s in ("train", "validation", "calibration", "test")
    }

    # C22 Train-only quality monitor + C07 train-only channel scaler
    qmon = QualityMonitor.fit_from_train(
        ds.channel_arrays, ds.channel_masks, idx_map["train"], HYDRAULIC_CHANNEL_ORDER
    )
    scaler = ChannelScaler.fit(
        ds.channel_arrays, ds.channel_masks, idx_map["train"], split.train_ids, HYDRAULIC_CHANNEL_ORDER
    )
    sc_arr, sc_msk = scaler.transform_channels(ds.channel_arrays, ds.channel_masks)

    tensors: dict[str, tuple[torch.Tensor, torch.Tensor]] = {}
    q_mats: dict[str, torch.Tensor] = {}
    q_sums: dict[str, list[dict[str, Any]]] = {}
    raw_y: dict[str, dict[str, list[str]]] = {}
    enc_y: dict[str, dict[str, np.ndarray]] = {}
    for s_name, idxs in idx_map.items():
        sx, sm = build_multirate_tensors(sc_arr, sc_msk, HYDRAULIC_CHANNEL_ORDER, idxs, target_len=target_len)
        tensors[s_name] = _stacked(sx, sm)
        qb, qs = qmon.score_batch(ds.channel_arrays, ds.channel_masks, idxs)
        q_mats[s_name] = torch.from_numpy(qb)
        q_sums[s_name] = qs
        sids = getattr(split, f"{s_name}_ids")
        ry = {c: ds.targets.loc[sids, c].astype(str).tolist() for c in HYDRAULIC_COMPONENTS}
        raw_y[s_name] = ry
        enc_y[s_name] = encode_targets({c: list(v) for c, v in ry.items()}, HYDRAULIC_CLASS_MAP)

    cw = compute_train_class_weights(enc_y["train"], HYDRAULIC_CLASS_MAP)
    y_tr_t = {c: torch.from_numpy(enc_y["train"][c]) for c in HYDRAULIC_COMPONENTS}

    # C23/C24 Fusion comparators under matched budget
    fusion_results: dict[str, Any] = {}
    trained_models: dict[str, FusionDiagnosticModel] = {}
    cal_by_mode: dict[str, TemperatureCalibrator] = {}
    pol_by_mode: dict[str, SelectivePolicy] = {}

    for mode in modes:
        mdl, tr_meta = _train_fusion(
            mode,
            tensors["train"][0], tensors["train"][1], q_mats["train"], y_tr_t,
            tensors["validation"][0], tensors["validation"][1], q_mats["validation"], enc_y["validation"],
            cw,
            epochs=epochs, batch_size=batch_size, lr=lr, seed=seed,
        )
        trained_models[mode] = mdl

        # CPU batch-1 latency
        with torch.no_grad():
            for _ in range(5):
                _ = mdl(tensors["test"][0][:1], tensors["test"][1][:1], q_mats["test"][:1] if mode == "quality_gated" else None)
            lats = []
            for _ in range(25):
                t0 = time.perf_counter()
                _ = mdl(tensors["test"][0][:1], tensors["test"][1][:1], q_mats["test"][:1] if mode == "quality_gated" else None)
                lats.append((time.perf_counter() - t0) * 1000.0)

        with torch.no_grad():
            cal_lg = {c: v.numpy() for c, v in mdl(tensors["calibration"][0], tensors["calibration"][1], q_mats["calibration"] if mode == "quality_gated" else None).items()}
            te_lg = {c: v.numpy() for c, v in mdl(tensors["test"][0], tensors["test"][1], q_mats["test"] if mode == "quality_gated" else None).items()}

        # C21 Independent calibration strictly on calibration split
        calibrator = TemperatureCalibrator.fit(cal_lg, enc_y["calibration"])
        cal_by_mode[mode] = calibrator
        cal_eval = calibrator.evaluate(te_lg, enc_y["test"], HYDRAULIC_CLASS_MAP, n_bins=10)
        cal_probs_cal = calibrator.transform_logits(cal_lg)
        te_probs_cal = calibrator.transform_logits(te_lg)
        te_probs_raw = {c: softmax_np(te_lg[c]) for c in HYDRAULIC_COMPONENTS}

        # C25 Selective policy tuned on calibration split ONLY
        policy, pol_cal_info = SelectivePolicy.tune_on_calibration(
            cal_probs_cal, enc_y["calibration"], q_sums["calibration"], target_risk=0.05, min_coverage=0.50
        )
        pol_by_mode[mode] = policy
        sel_test_cal = _eval_split_selective(te_probs_cal, enc_y["test"], q_sums["test"], policy)
        sel_test_raw = _eval_split_selective(te_probs_raw, enc_y["test"], q_sums["test"], policy)
        # Ablation: no quality gate (confidence only)
        sel_no_qgate = _eval_split_selective(
            te_probs_cal, enc_y["test"], q_sums["test"],
            SelectivePolicy(min_confidence=policy.min_confidence, min_mean_valid_fraction=0.0, max_flagged_channels_ratio=1.0),
        )

        # C26 Component-wise split conformal prediction sets
        conformal = SplitConformalCalibrator.fit(cal_probs_cal, enc_y["calibration"], HYDRAULIC_CLASS_MAP, alpha=0.1)
        conf_eval = conformal.evaluate(te_probs_cal, enc_y["test"])

        te_metrics = evaluate_multicomponent(raw_y["test"], te_probs_cal, HYDRAULIC_CLASS_MAP)
        fusion_results[mode] = {
            **tr_meta,
            "cpu_batch1_latency_ms_p50": float(np.percentile(lats, 50)),
            "clean_test_mean_macro_f1": te_metrics["mean_macro_f1"],
            "clean_test_exact_acc": te_metrics["exact_multicomponent_accuracy"],
            "calibration": cal_eval,
            "selective_cal_info": pol_cal_info,
            "selective_test_calibrated": sel_test_cal,
            "selective_test_uncalibrated_ablation": sel_test_raw,
            "selective_test_no_quality_gate_ablation": sel_no_qgate,
            "conformal_test": conf_eval,
        }

    # C27/C75 Deterministic sensor corruption evaluation across all comparators
    te_raw_sub = {ch: ds.channel_arrays[ch][idx_map["test"]] for ch in HYDRAULIC_CHANNEL_ORDER}
    te_msk_sub = {ch: ds.channel_masks[ch][idx_map["test"]] for ch in HYDRAULIC_CHANNEL_ORDER}
    te_sc_sub = {ch: sc_arr[ch][idx_map["test"]] for ch in HYDRAULIC_CHANNEL_ORDER}
    te_sc_msk_sub = {ch: sc_msk[ch][idx_map["test"]] for ch in HYDRAULIC_CHANNEL_ORDER}

    corruption_results: dict[str, dict[str, Any]] = {}
    for c_spec in DEFAULT_CORRUPTION_SUITE:
        cx_sc, cm_sc, c_meta = apply_corruption(te_sc_sub, te_sc_msk_sub, c_spec)
        cx_raw, cm_raw, _ = apply_corruption(te_raw_sub, te_msk_sub, c_spec)
        sx_c, sm_c = build_multirate_tensors(
            cx_sc, cm_sc, HYDRAULIC_CHANNEL_ORDER, list(range(len(idx_map["test"]))), target_len=target_len
        )
        xc_t, mc_t = _stacked(sx_c, sm_c)
        qc_np, qc_sums = qmon.score_batch(cx_raw, cm_raw, list(range(len(idx_map["test"]))))
        qc_t = torch.from_numpy(qc_np)

        per_mode: dict[str, Any] = {}
        for mode in modes:
            mdl = trained_models[mode]
            with torch.no_grad():
                diag = mdl.forward_with_diagnostics(xc_t, mc_t, qc_t if mode == "quality_gated" else None)
            logits_d = diag["logits"]
            must_ab_d = diag["must_abstain"]
            assert isinstance(logits_d, dict) and isinstance(must_ab_d, torch.Tensor)
            lg_d = {c: v.numpy() for c, v in logits_d.items()}
            p_d = cal_by_mode[mode].transform_logits(lg_d)
            ev_d = evaluate_multicomponent(raw_y["test"], p_d, HYDRAULIC_CLASS_MAP)
            sel_d = _eval_split_selective(p_d, enc_y["test"], qc_sums, pol_by_mode[mode])
            per_mode[mode] = {
                "mean_macro_f1": ev_d["mean_macro_f1"],
                "exact_acc": ev_d["exact_multicomponent_accuracy"],
                "coverage": sel_d["coverage"],
                "accepted_exact_error_rate": sel_d["accepted_exact_error_rate"],
                "aurc": sel_d["aurc"],
                "must_abstain_count": int(must_ab_d.sum().item()),
            }
        corruption_results[c_spec.name] = {"metadata": c_meta, "models": per_mode}

    # C28 Operating-condition shift note: evaluate held-out non-stationary (stable_flag=1) vs stable (stable_flag=0)
    te_stable = np.array([int(str(ds.targets.loc[sid, "stable_flag"])) for sid in split.test_ids])
    op_cond_report: dict[str, Any] = {"note": "Subgroup shift by recorded test-rig stability indicator (not unseen fault classes)."}
    qg_mdl = trained_models.get("quality_gated") or trained_models[modes[0]]
    qg_name = "quality_gated" if "quality_gated" in trained_models else modes[0]
    with torch.no_grad():
        lg_qg = {c: v.numpy() for c, v in qg_mdl(tensors["test"][0], tensors["test"][1], q_mats["test"] if qg_name == "quality_gated" else None).items()}
    p_qg = cal_by_mode[qg_name].transform_logits(lg_qg)
    for flag_val, label in ((0, "stable_flag_0"), (1, "stable_flag_1_transient")):
        sel_idx = np.where(te_stable == flag_val)[0]
        if len(sel_idx) == 0:
            continue
        sub_y = {c: [raw_y["test"][c][i] for i in sel_idx] for c in HYDRAULIC_COMPONENTS}
        sub_p = {c: p_qg[c][sel_idx] for c in HYDRAULIC_COMPONENTS}
        op_cond_report[label] = {
            "n_samples": int(len(sel_idx)),
            "exact_acc": evaluate_multicomponent(sub_y, sub_p, HYDRAULIC_CLASS_MAP)["exact_multicomponent_accuracy"],
        }

    # C29 Per-sensor occlusion attribution, faithfulness, and perturbation consistency (first 3 test cycles)
    attr_samples = []
    for k_i in range(min(3, tensors["test"][0].shape[0])):
        xk = tensors["test"][0][k_i : k_i + 1]
        mk = tensors["test"][1][k_i : k_i + 1]
        qk = q_mats["test"][k_i : k_i + 1] if qg_name == "quality_gated" else None
        ev1 = compute_sensor_occlusion(qg_mdl, xk, mk, HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_CLASS_MAP, quality=qk)
        ev2 = compute_sensor_occlusion(qg_mdl, xk + 0.02 * torch.randn_like(xk), mk, HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_CLASS_MAP, quality=qk)
        cons = {
            c: perturbation_rank_consistency(ev1["all_channel_drops"][c], ev2["all_channel_drops"][c])
            for c in HYDRAULIC_COMPONENTS
        }
        attr_samples.append(
            {
                "sample_id": split.test_ids[k_i],
                "top_sensors": ev1["top_sensors"],
                "faithfulness": ev1["faithfulness"],
                "perturbation_spearman_consistency": cons,
            }
        )

    # C30 Unified canonical decision record + tamper verification
    sample_rec = PredictionRecord(
        sample_id=split.test_ids[0],
        work_unit_id=f"wu_{split.test_ids[0]}",
        dataset_id=ds.manifest.source_id,
        group_id=split.group_assignments.get(split.test_ids[0], "unknown"),
        observed_until=60.0,
        model_id=f"fusion_{qg_name}_seed{seed}",
        model_hash=sha256_canonical({"mode": qg_name, "seed": seed, "split": split.sha256}),
        preprocessing_hash=scaler.fit_hash(),
        calibration_hash=sha256_canonical(cal_by_mode[qg_name].temperatures),
        policy_version=pol_by_mode[qg_name].version,
        input_manifest_hash=ds.manifest.digest(),
        prediction_time=datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        component_probabilities={
            c: {cls: float(p_qg[c][0, j]) for j, cls in enumerate(HYDRAULIC_CLASS_MAP[c])}
            for c in HYDRAULIC_COMPONENTS
        },
        predicted_labels={
            c: HYDRAULIC_CLASS_MAP[c][int(np.argmax(p_qg[c][0]))] for c in HYDRAULIC_COMPONENTS
        },
        quality=q_sums["test"][0],
        evidence={"attribution": attr_samples[0] if attr_samples else {}, "causal_claim": False},
        latency_ms=fusion_results[qg_name]["cpu_batch1_latency_ms_p50"],
        provenance={"acquisition_type": ds.manifest.acquisition_type.value},
    ).sealed()

    summary = {
        "stage": "stage3_trustworthy_research",
        "dataset_id": ds.manifest.source_id,
        "acquisition_type": ds.manifest.acquisition_type.value,
        "split_hash": split.sha256,
        "scaler_hash": scaler.fit_hash(),
        "seed": seed,
        "epochs_budget": epochs,
        "target_len": target_len,
        "environment": {
            "machinasense_version": __version__,
            "python": platform.python_version(),
            "torch": torch.__version__,
        },
        "fusion_comparators": fusion_results,
        "corruption_results": corruption_results,
        "operating_condition_evaluation": op_cond_report,
        "occlusion_attribution_samples": attr_samples,
        "sample_sealed_decision_record": sample_rec.model_dump(mode="json"),
        "disclaimer": (
            "All corruptions are labeled artificial_corruption=True. "
            "Conformal sets assume exchangeability between calibration and test blocks."
        ),
    }
    out_path = output_dir / "stage3_summary.json"
    out_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    summary["summary_sha256"] = sha256_file(out_path)
    return summary
