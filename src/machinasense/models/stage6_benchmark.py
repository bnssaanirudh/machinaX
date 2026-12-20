"""Stage VI & X multi-seed matched benchmark matrix + negative controls (C54, C92, C93, C95).

Uses seeds (17, 42, 88) on the frozen real UCI Hydraulic 447 blocked split:
- Classical baselines: majority, logistic_regression, random_forest, gradient_boosting
- Deep baselines: cnn1d, gru, tcn (matched epoch budget)
- Fusion comparators: concat, mask_only, quality_gated (matched epoch budget, safe regularized temp scaling)
- Corruption evaluations: missing_6ch, noise_0_5, bias_drift_1_0, compound_sev_0_8, all_missing
- Negative leakage controls (C93): shuffled-label control & shuffled-quality-mask diagnostic control
- Paired block-level bootstrap CIs and Holm-Bonferroni adjustments
- Saves per-sample JSONL + SHA-256 hashes for second-process independent recomputation (C55, C94)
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
from machinasense.calibration.selective import SelectivePolicy
from machinasense.calibration.temperature import TemperatureCalibrator
from machinasense.data.hydraulic_cache import load_hydraulic_cached
from machinasense.data.hydraulic_spec import (
    HYDRAULIC_CHANNEL_ORDER,
    HYDRAULIC_CLASS_MAP,
    HYDRAULIC_COMPONENTS,
)
from machinasense.data.splits import load_split_manifest
from machinasense.evaluation.metrics import evaluate_multicomponent
from machinasense.evaluation.stats_audit import (
    holm_bonferroni_adjust,
    paired_group_bootstrap_ci,
)
from machinasense.features.preprocess import (
    ChannelScaler,
    TabularPreprocessor,
    extract_statistical_features,
)
from machinasense.features.quality import QualityMonitor
from machinasense.hashing import sha256_file
from machinasense.models.classical import MultiComponentClassicalModel
from machinasense.models.cnn1d import CompactCNN1D
from machinasense.models.losses import (
    MaskedMultiTaskLoss,
    compute_train_class_weights,
    encode_targets,
)
from machinasense.models.stage3_runner import _eval_split_selective, _stacked, _train_fusion
from machinasense.models.temporal import CompactGRU, CompactTCN
from machinasense.models.tensor_adapter import (
    MultirateCycleDataset,
    build_multirate_tensors,
    make_deterministic_loader,
)
from machinasense.models.trainer import (
    TrainConfig,
    predict_loader,
    seed_everything,
    train_multitask_model,
)
from machinasense.robustness.corruptions import CorruptionSpec, apply_corruption

MATRIX_CORRUPTIONS: tuple[CorruptionSpec, ...] = (
    CorruptionSpec("missing_6ch", "missing_channel", 6.0 / 17.0, seed=102),
    CorruptionSpec("noise_0_5", "additive_noise", 0.50, seed=104),
    CorruptionSpec("bias_drift_1_0", "bias_drift", 1.00, seed=107),
    CorruptionSpec("compound_sev_0_8", "compound_multi", 0.80, seed=111),
    CorruptionSpec("all_missing", "all_missing", 1.00, seed=112),
)


def _save_jsonl(
    out_path: Path,
    sids: list[str],
    gids: list[str],
    y_true_dict: dict[str, list[str]],
    probs_dict: dict[str, np.ndarray],
    model_name: str,
    seed: int,
    stable_flags: dict[str, int],
    acquisition_type: str,
) -> tuple[str, dict[str, list[str]]]:
    preds_str = {
        c: [HYDRAULIC_CLASS_MAP[c][int(i)] for i in np.argmax(probs_dict[c], axis=1)]
        for c in HYDRAULIC_COMPONENTS
    }
    lines: list[str] = []
    for i, sid in enumerate(sids):
        lines.append(
            json.dumps(
                {
                    "sample_id": sid,
                    "work_unit_id": f"wu_{sid}",
                    "group_id": gids[i],
                    "split": "test",
                    "model": model_name,
                    "seed": seed,
                    "y_true": {c: y_true_dict[c][i] for c in HYDRAULIC_COMPONENTS},
                    "y_pred": {c: preds_str[c][i] for c in HYDRAULIC_COMPONENTS},
                    "probabilities": {
                        c: {
                            cls: float(probs_dict[c][i, j])
                            for j, cls in enumerate(HYDRAULIC_CLASS_MAP[c])
                        }
                        for c in HYDRAULIC_COMPONENTS
                    },
                    "abstain": False,
                    "reason_codes": [],
                    "metadata": {
                        "stable_flag": stable_flags[sid],
                        "acquisition_type": acquisition_type,
                    },
                },
                sort_keys=True,
            )
        )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return sha256_file(out_path), preds_str


def _per_sample_exact_vec(
    y_true_dict: dict[str, list[str]],
    preds_str: dict[str, list[str]],
    n: int,
) -> np.ndarray:
    return np.array(
        [
            1.0 if all(preds_str[c][i] == y_true_dict[c][i] for c in HYDRAULIC_COMPONENTS) else 0.0
            for i in range(n)
        ],
        dtype=np.float64,
    )


def run_benchmark_matrix(
    data_dir: Path,
    split_manifest_path: Path,
    output_dir: Path,
    *,
    seeds: tuple[int, ...] = (17, 42, 88),
    target_len: int = 60,
    deep_epochs: int = 12,
    batch_size: int = 32,
    lr: float = 3e-3,
    protocol_hash: str = "",
) -> dict[str, Any]:
    """Execute 3-seed matched benchmark matrix + negative controls + paired block bootstrap."""
    output_dir.mkdir(parents=True, exist_ok=True)
    preds_dir = output_dir / "predictions"
    preds_dir.mkdir(parents=True, exist_ok=True)

    ds = load_hydraulic_cached(data_dir, block_size=20)
    split = load_split_manifest(split_manifest_path)
    sid_to_idx = {sid: i for i, sid in enumerate(ds.sample_ids)}
    idx_map = {
        s: [sid_to_idx[sid] for sid in getattr(split, f"{s}_ids")]
        for s in ("train", "validation", "calibration", "test")
    }
    stable_flags = {sid: int(str(ds.targets.loc[sid, "stable_flag"])) for sid in ds.sample_ids}
    te_gids = [split.group_assignments.get(sid, "unknown") for sid in split.test_ids]
    y_raw = {
        s: {c: ds.targets.loc[getattr(split, f"{s}_ids"), c].astype(str).tolist() for c in HYDRAULIC_COMPONENTS}
        for s in ("train", "validation", "calibration", "test")
    }
    y_enc = {
        s: encode_targets({c: list(v) for c, v in y_raw[s].items()}, HYDRAULIC_CLASS_MAP)
        for s in ("train", "validation", "calibration", "test")
    }

    # Train-only preprocessing shared across all seeds/models (identical frozen split!)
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
    tab_prep = TabularPreprocessor.fit(feats["train"], fnames, split.train_ids)
    X_tab = {s: tab_prep.transform(feats[s]) for s in feats}

    tensors_dict: dict[str, tuple[dict[str, np.ndarray], dict[str, np.ndarray]]] = {}
    tensors_stack: dict[str, tuple[torch.Tensor, torch.Tensor]] = {}
    q_mats: dict[str, torch.Tensor] = {}
    q_sums: dict[str, list[dict[str, Any]]] = {}
    for s_name, idxs in idx_map.items():
        sx, sm = build_multirate_tensors(sc_arr, sc_msk, HYDRAULIC_CHANNEL_ORDER, idxs, target_len=target_len)
        tensors_dict[s_name] = (sx, sm)
        tensors_stack[s_name] = _stacked(sx, sm)
        qb, qs = qmon.score_batch(ds.channel_arrays, ds.channel_masks, idxs)
        q_mats[s_name] = torch.from_numpy(qb)
        q_sums[s_name] = qs

    # Precompute corrupted test tensors
    te_raw_sub = {ch: ds.channel_arrays[ch][idx_map["test"]] for ch in HYDRAULIC_CHANNEL_ORDER}
    te_msk_sub = {ch: ds.channel_masks[ch][idx_map["test"]] for ch in HYDRAULIC_CHANNEL_ORDER}
    te_sc_sub = {ch: sc_arr[ch][idx_map["test"]] for ch in HYDRAULIC_CHANNEL_ORDER}
    te_sc_msk_sub = {ch: sc_msk[ch][idx_map["test"]] for ch in HYDRAULIC_CHANNEL_ORDER}
    corrupted_cache: dict[str, tuple[torch.Tensor, torch.Tensor, torch.Tensor, list[dict[str, Any]]]] = {}
    for cspec in MATRIX_CORRUPTIONS:
        cx_sc, cm_sc, _ = apply_corruption(te_sc_sub, te_sc_msk_sub, cspec)
        cx_raw, cm_raw, _ = apply_corruption(te_raw_sub, te_msk_sub, cspec)
        sx_c, sm_c = build_multirate_tensors(
            cx_sc, cm_sc, HYDRAULIC_CHANNEL_ORDER, list(range(len(idx_map["test"]))), target_len=target_len
        )
        xc_t, mc_t = _stacked(sx_c, sm_c)
        qc_np, qc_s = qmon.score_batch(cx_raw, cm_raw, list(range(len(idx_map["test"]))))
        corrupted_cache[cspec.name] = (xc_t, mc_t, torch.from_numpy(qc_np), qc_s)

    cw = compute_train_class_weights(y_enc["train"], HYDRAULIC_CLASS_MAP)
    y_tr_t = {c: torch.from_numpy(y_enc["train"][c]) for c in HYDRAULIC_COMPONENTS}

    artifact_hashes: dict[str, str] = {}
    seed_runs: list[dict[str, Any]] = []
    exact_vecs_by_model: dict[str, list[np.ndarray]] = {}
    fusion_corr_summary: dict[str, dict[str, list[dict[str, Any]]]] = {
        m: {c.name: [] for c in MATRIX_CORRUPTIONS} for m in ("concat", "mask_only", "quality_gated")
    }
    cal_summary_by_model: dict[str, list[dict[str, Any]]] = {}
    negative_controls: list[dict[str, Any]] = []

    for seed in seeds:
        seed_everything(seed)
        # 1) Classical baselines
        for cls_name in ("majority", "logistic_regression", "random_forest", "gradient_boosting"):
            mdl = MultiComponentClassicalModel(cls_name, HYDRAULIC_CLASS_MAP, seed=seed)
            mdl.fit_select(X_tab["train"], y_raw["train"], X_tab["validation"], y_raw["validation"])
            t0 = time.perf_counter()
            probs = mdl.predict_proba(X_tab["test"])
            lat_ms = (time.perf_counter() - t0) * 1000.0 / len(split.test_ids)
            ev = evaluate_multicomponent(y_raw["test"], probs, HYDRAULIC_CLASS_MAP)
            jp = preds_dir / f"{cls_name}_seed{seed}.jsonl"
            fh, preds_str = _save_jsonl(
                jp, split.test_ids, te_gids, y_raw["test"], probs, cls_name, seed,
                stable_flags, ds.manifest.acquisition_type.value,
            )
            artifact_hashes[f"predictions/{jp.name}"] = fh
            exact_vecs_by_model.setdefault(cls_name, []).append(
                _per_sample_exact_vec(y_raw["test"], preds_str, len(split.test_ids))
            )
            seed_runs.append(
                {
                    "model": cls_name,
                    "family": "classical",
                    "seed": seed,
                    "n_test": len(split.test_ids),
                    "mean_macro_f1": ev["mean_macro_f1"],
                    "exact_acc": ev["exact_multicomponent_accuracy"],
                    "mean_bal_acc": ev["mean_balanced_accuracy"],
                    "fit_time_s": mdl.fit_time_s,
                    "infer_ms_per_sample": float(lat_ms),
                    "predictions_rel_path": f"predictions/{jp.name}",
                }
            )

        # 2) Deep baselines (cnn1d, gru, tcn)
        d_tr = MultirateCycleDataset(
            HYDRAULIC_CHANNEL_ORDER, tensors_dict["train"][0], tensors_dict["train"][1],
            y_enc["train"], split.train_ids, [split.group_assignments[s] for s in split.train_ids],
            uniform_length=True,
        )
        d_va = MultirateCycleDataset(
            HYDRAULIC_CHANNEL_ORDER, tensors_dict["validation"][0], tensors_dict["validation"][1],
            y_enc["validation"], split.validation_ids, [split.group_assignments[s] for s in split.validation_ids],
            uniform_length=True,
        )
        d_ca = MultirateCycleDataset(
            HYDRAULIC_CHANNEL_ORDER, tensors_dict["calibration"][0], tensors_dict["calibration"][1],
            y_enc["calibration"], split.calibration_ids, [split.group_assignments[s] for s in split.calibration_ids],
            uniform_length=True,
        )
        d_te = MultirateCycleDataset(
            HYDRAULIC_CHANNEL_ORDER, tensors_dict["test"][0], tensors_dict["test"][1],
            y_enc["test"], split.test_ids, te_gids, uniform_length=True,
        )
        l_tr = make_deterministic_loader(d_tr, batch_size=batch_size, shuffle=True, seed=seed)
        l_va = make_deterministic_loader(d_va, batch_size=batch_size, shuffle=False, seed=seed)
        l_ca = make_deterministic_loader(d_ca, batch_size=batch_size, shuffle=False, seed=seed)
        l_te = make_deterministic_loader(d_te, batch_size=batch_size, shuffle=False, seed=seed)

        for arch in ("cnn1d", "gru", "tcn"):
            seed_everything(seed)
            if arch == "cnn1d":
                nn_mdl: torch.nn.Module = CompactCNN1D(len(HYDRAULIC_CHANNEL_ORDER), HYDRAULIC_CLASS_MAP, hidden_dim=48)
            elif arch == "gru":
                nn_mdl = CompactGRU(len(HYDRAULIC_CHANNEL_ORDER), HYDRAULIC_CLASS_MAP, hidden_dim=48)
            else:
                nn_mdl = CompactTCN(len(HYDRAULIC_CHANNEL_ORDER), HYDRAULIC_CLASS_MAP, hidden_dim=40)
            crit = MaskedMultiTaskLoss(list(HYDRAULIC_COMPONENTS), class_weights=cw)
            tr_res = train_multitask_model(
                nn_mdl, l_tr, l_va, crit, HYDRAULIC_CLASS_MAP,
                TrainConfig(epochs=deep_epochs, lr=lr, patience=5, seed=seed, device="cpu"),
                output_dir / "tmp_ckpts" / f"{arch}_s{seed}",
            )
            ca_lg, _, _, _, _ = predict_loader(nn_mdl, l_ca, HYDRAULIC_CLASS_MAP)
            te_lg, te_probs_raw, _, _, lat_ms = predict_loader(nn_mdl, l_te, HYDRAULIC_CLASS_MAP)
            cal = TemperatureCalibrator.fit(ca_lg, y_enc["calibration"], t_min=0.35, reg_lambda=0.01)
            cal_ev = cal.evaluate(te_lg, y_enc["test"], HYDRAULIC_CLASS_MAP)
            te_probs_cal = cal.transform_logits(te_lg)
            ev = evaluate_multicomponent(y_raw["test"], te_probs_cal, HYDRAULIC_CLASS_MAP)
            jp = preds_dir / f"{arch}_seed{seed}.jsonl"
            fh, preds_str = _save_jsonl(
                jp, split.test_ids, te_gids, y_raw["test"], te_probs_cal, arch, seed,
                stable_flags, ds.manifest.acquisition_type.value,
            )
            artifact_hashes[f"predictions/{jp.name}"] = fh
            exact_vecs_by_model.setdefault(arch, []).append(
                _per_sample_exact_vec(y_raw["test"], preds_str, len(split.test_ids))
            )
            cal_summary_by_model.setdefault(arch, []).append(
                {
                    "seed": seed,
                    "temps": cal.temperatures,
                    "mean_raw_nll": float(np.mean([cal_ev["components"][c]["uncalibrated"]["nll"] for c in HYDRAULIC_COMPONENTS])),
                    "mean_cal_nll": float(np.mean([cal_ev["components"][c]["calibrated"]["nll"] for c in HYDRAULIC_COMPONENTS])),
                    "mean_raw_ece": float(np.mean([cal_ev["components"][c]["uncalibrated"]["ece"] for c in HYDRAULIC_COMPONENTS])),
                    "mean_cal_ece": float(np.mean([cal_ev["components"][c]["calibrated"]["ece"] for c in HYDRAULIC_COMPONENTS])),
                }
            )
            seed_runs.append(
                {
                    "model": arch,
                    "family": "deep_mvp",
                    "seed": seed,
                    "n_test": len(split.test_ids),
                    "mean_macro_f1": ev["mean_macro_f1"],
                    "exact_acc": ev["exact_multicomponent_accuracy"],
                    "mean_bal_acc": ev["mean_balanced_accuracy"],
                    "param_count": int(nn_mdl.count_parameters()),  # type: ignore[operator]
                    "fit_time_s": tr_res.total_time_s,
                    "infer_ms_per_sample": float(lat_ms),
                    "predictions_rel_path": f"predictions/{jp.name}",
                }
            )

        # 3) Fusion comparators with safe regularized temperature scaling
        for mode in ("concat", "mask_only", "quality_gated"):
            f_mdl, f_meta = _train_fusion(
                mode,
                tensors_stack["train"][0], tensors_stack["train"][1], q_mats["train"], y_tr_t,
                tensors_stack["validation"][0], tensors_stack["validation"][1], q_mats["validation"], y_enc["validation"],
                cw, epochs=deep_epochs, batch_size=batch_size, lr=lr, seed=seed,
            )
            with torch.no_grad():
                ca_lg = {c: v.numpy() for c, v in f_mdl(tensors_stack["calibration"][0], tensors_stack["calibration"][1], q_mats["calibration"] if mode == "quality_gated" else None).items()}
                te_lg = {c: v.numpy() for c, v in f_mdl(tensors_stack["test"][0], tensors_stack["test"][1], q_mats["test"] if mode == "quality_gated" else None).items()}
            cal = TemperatureCalibrator.fit(ca_lg, y_enc["calibration"], t_min=0.35, reg_lambda=0.01)
            cal_ev = cal.evaluate(te_lg, y_enc["test"], HYDRAULIC_CLASS_MAP)
            ca_p = cal.transform_logits(ca_lg)
            te_p = cal.transform_logits(te_lg)
            pol, _ = SelectivePolicy.tune_on_calibration(
                ca_p, y_enc["calibration"], q_sums["calibration"], target_risk=0.05, min_coverage=0.50
            )
            sel_te = _eval_split_selective(te_p, y_enc["test"], q_sums["test"], pol)
            ev = evaluate_multicomponent(y_raw["test"], te_p, HYDRAULIC_CLASS_MAP)
            mkey = f"fusion_{mode}"
            jp = preds_dir / f"{mkey}_seed{seed}.jsonl"
            fh, preds_str = _save_jsonl(
                jp, split.test_ids, te_gids, y_raw["test"], te_p, mkey, seed,
                stable_flags, ds.manifest.acquisition_type.value,
            )
            artifact_hashes[f"predictions/{jp.name}"] = fh
            exact_vecs_by_model.setdefault(mkey, []).append(
                _per_sample_exact_vec(y_raw["test"], preds_str, len(split.test_ids))
            )
            cal_summary_by_model.setdefault(mkey, []).append(
                {
                    "seed": seed,
                    "temps": cal.temperatures,
                    "mean_raw_nll": float(np.mean([cal_ev["components"][c]["uncalibrated"]["nll"] for c in HYDRAULIC_COMPONENTS])),
                    "mean_cal_nll": float(np.mean([cal_ev["components"][c]["calibrated"]["nll"] for c in HYDRAULIC_COMPONENTS])),
                    "mean_raw_ece": float(np.mean([cal_ev["components"][c]["uncalibrated"]["ece"] for c in HYDRAULIC_COMPONENTS])),
                    "mean_cal_ece": float(np.mean([cal_ev["components"][c]["calibrated"]["ece"] for c in HYDRAULIC_COMPONENTS])),
                    "clean_aurc": sel_te["aurc"],
                    "clean_cov": sel_te["coverage"],
                }
            )
            seed_runs.append(
                {
                    "model": mkey,
                    "family": "fusion",
                    "seed": seed,
                    "n_test": len(split.test_ids),
                    "mean_macro_f1": ev["mean_macro_f1"],
                    "exact_acc": ev["exact_multicomponent_accuracy"],
                    "mean_bal_acc": ev["mean_balanced_accuracy"],
                    "param_count": f_meta["param_count"],
                    "fit_time_s": f_meta["train_time_s"],
                    "clean_aurc": sel_te["aurc"],
                    "clean_coverage": sel_te["coverage"],
                    "predictions_rel_path": f"predictions/{jp.name}",
                }
            )
            for cspec in MATRIX_CORRUPTIONS:
                xc_t, mc_t, qc_t, qc_s = corrupted_cache[cspec.name]
                with torch.no_grad():
                    diag = f_mdl.forward_with_diagnostics(xc_t, mc_t, qc_t if mode == "quality_gated" else None)
                logits_c = diag["logits"]
                must_ab_c = diag["must_abstain"]
                assert isinstance(logits_c, dict) and isinstance(must_ab_c, torch.Tensor)
                lg_c = {c: v.numpy() for c, v in logits_c.items()}
                pc = cal.transform_logits(lg_c)
                ec = evaluate_multicomponent(y_raw["test"], pc, HYDRAULIC_CLASS_MAP)
                sc = _eval_split_selective(pc, y_enc["test"], qc_s, pol)
                fusion_corr_summary[mode][cspec.name].append(
                    {
                        "seed": seed,
                        "mean_macro_f1": ec["mean_macro_f1"],
                        "coverage": sc["coverage"],
                        "aurc": sc["aurc"],
                        "must_abstain_count": int(must_ab_c.sum().item()),
                    }
                )

            # Negative diagnostic control (seed 42 only): shuffled quality vector under noise_0_5
            if seed == seeds[0] and mode == "quality_gated":
                xc_t, mc_t, qc_t, qc_s = corrupted_cache["noise_0_5"]
                rng_c = np.random.default_rng(999)
                perm = rng_c.permutation(qc_t.shape[1])
                with torch.no_grad():
                    lg_shuf = {c: v.numpy() for c, v in f_mdl(xc_t, mc_t, qc_t[:, perm, :]).items()}
                p_shuf = cal.transform_logits(lg_shuf)
                ev_shuf = evaluate_multicomponent(y_raw["test"], p_shuf, HYDRAULIC_CLASS_MAP)
                negative_controls.append(
                    {
                        "control": "shuffled_quality_channels_noise_0_5",
                        "model": mkey,
                        "seed": seed,
                        "mean_macro_f1": ev_shuf["mean_macro_f1"],
                        "note": "Diagnostic-only perturbation control checking channel-quality alignment sensitivity.",
                    }
                )

    # Negative leakage control (C93): shuffled training labels (logistic regression must drop near chance!)
    rng_lbl = np.random.default_rng(2026)
    y_shuf = {c: list(rng_lbl.permutation(y_raw["train"][c])) for c in HYDRAULIC_COMPONENTS}
    shuf_mdl = MultiComponentClassicalModel("logistic_regression", HYDRAULIC_CLASS_MAP, seed=42)
    shuf_mdl.fit_select(X_tab["train"], y_shuf, X_tab["validation"], y_raw["validation"])
    shuf_ev = evaluate_multicomponent(y_raw["test"], shuf_mdl.predict_proba(X_tab["test"]), HYDRAULIC_CLASS_MAP)
    negative_controls.append(
        {
            "control": "shuffled_train_labels_logistic_regression",
            "expected": "near_chance_macro_f1_lt_0_35",
            "observed_mean_macro_f1": shuf_ev["mean_macro_f1"],
            "leakage_pass": bool(shuf_ev["mean_macro_f1"] < 0.35),
        }
    )

    # Aggregate across seeds (mean, std, min, max — never cherry-picking best seed!)
    models_agg: dict[str, Any] = {}
    for m_name in sorted({r["model"] for r in seed_runs}):
        rows = [r for r in seed_runs if r["model"] == m_name]
        f1s = [r["mean_macro_f1"] for r in rows]
        accs = [r["exact_acc"] for r in rows]
        models_agg[m_name] = {
            "family": rows[0]["family"],
            "n_seeds": len(rows),
            "seeds": [r["seed"] for r in rows],
            "macro_f1_mean": float(np.mean(f1s)),
            "macro_f1_std": float(np.std(f1s, ddof=1)) if len(f1s) > 1 else 0.0,
            "macro_f1_min": float(np.min(f1s)),
            "macro_f1_max": float(np.max(f1s)),
            "exact_acc_mean": float(np.mean(accs)),
            "exact_acc_std": float(np.std(accs, ddof=1)) if len(accs) > 1 else 0.0,
        }

    # Paired block-level bootstrap comparisons (seed-averaged exact accuracy per test sample)
    avg_vecs = {m: np.mean(np.stack(vs, axis=0), axis=0) for m, vs in exact_vecs_by_model.items()}
    comparisons_spec = [
        ("cnn1d_vs_logistic_regression", "cnn1d", "logistic_regression"),
        ("cnn1d_vs_gru", "cnn1d", "gru"),
        ("cnn1d_vs_tcn", "cnn1d", "tcn"),
        ("fusion_quality_gated_vs_mask_only", "fusion_quality_gated", "fusion_mask_only"),
        ("fusion_quality_gated_vs_concat", "fusion_quality_gated", "fusion_concat"),
    ]
    paired_stats: dict[str, Any] = {}
    raw_ps: dict[str, float] = {}
    for key, ma, mb in comparisons_spec:
        if ma in avg_vecs and mb in avg_vecs:
            res_ci = paired_group_bootstrap_ci(avg_vecs[ma], avg_vecs[mb], te_gids, n_boot=1000, seed=42)
            paired_stats[key] = res_ci
            if res_ci.get("bootstrap_p_two_sided") is not None:
                raw_ps[key] = float(res_ci["bootstrap_p_two_sided"])
    holm_p = holm_bonferroni_adjust(raw_ps)
    for k, hp in holm_p.items():
        paired_stats[k]["holm_bonferroni_p"] = hp

    # Aggregate corruption AURC/F1 across seeds
    fusion_corr_agg: dict[str, dict[str, Any]] = {}
    for mode, cmap in fusion_corr_summary.items():
        fusion_corr_agg[mode] = {}
        for cname, entries in cmap.items():
            fusion_corr_agg[mode][cname] = {
                "macro_f1_mean": float(np.mean([e["mean_macro_f1"] for e in entries])),
                "macro_f1_std": float(np.std([e["mean_macro_f1"] for e in entries], ddof=1)) if len(entries) > 1 else 0.0,
                "aurc_mean": float(np.mean([e["aurc"] for e in entries])),
                "aurc_std": float(np.std([e["aurc"] for e in entries], ddof=1)) if len(entries) > 1 else 0.0,
                "coverage_mean": float(np.mean([e["coverage"] for e in entries])),
                "all_missing_abstain_min": int(min(e["must_abstain_count"] for e in entries)),
            }

    summary = {
        "stage": "multiseed_benchmark_matrix",
        "protocol_hash": protocol_hash,
        "dataset_id": ds.manifest.source_id,
        "acquisition_type": ds.manifest.acquisition_type.value,
        "manifest_digest": ds.manifest.digest(),
        "split_hash": split.sha256,
        "scaler_hash": scaler.fit_hash(),
        "components": list(HYDRAULIC_COMPONENTS),
        "n_test_samples": len(split.test_ids),
        "n_test_groups": len(set(te_gids)),
        "seeds": list(seeds),
        "deep_epochs_budget": deep_epochs,
        "target_len": target_len,
        "environment": {
            "machinasense_version": __version__,
            "python": platform.python_version(),
            "torch": torch.__version__,
            "platform": platform.platform(),
        },
        "generated_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "models_aggregated": models_agg,
        "calibration_summary": cal_summary_by_model,
        "fusion_corruption_aggregated": fusion_corr_agg,
        "paired_block_bootstrap": paired_stats,
        "negative_controls": negative_controls,
        "seed_runs": seed_runs,
        "artifact_hashes": artifact_hashes,
        "caveat": (
            "Experimental hydraulic lab test rig (not field fleet). "
            "Blocked split has 17 test blocks; cooler_condition has only 3 macro-runs overall."
        ),
    }
    out_file = output_dir / "matrix_summary.json"
    out_file.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    summary["summary_sha256"] = sha256_file(out_file)
    return summary
