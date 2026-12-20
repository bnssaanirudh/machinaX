"""Protocol v1.2: Domain-randomized quality-augmented fusion training (3 seeds, frozen split).

Does NOT overwrite historical v1.1 matrix_uci447_3seed artifacts.
Tests whether exposing ``quality_gated`` (and comparators) strictly to train-only synthetic
sensor corruptions + live recomputed quality vectors closes the clean-vs-corrupted gap.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import torch
from sklearn.metrics import f1_score

from machinasense.calibration.selective import SelectivePolicy
from machinasense.calibration.temperature import TemperatureCalibrator, softmax_np
from machinasense.data.hydraulic_cache import load_hydraulic_cached
from machinasense.data.hydraulic_spec import (
    HYDRAULIC_CHANNEL_ORDER,
    HYDRAULIC_CLASS_MAP,
    HYDRAULIC_COMPONENTS,
)
from machinasense.data.splits import load_split_manifest
from machinasense.evaluation.metrics import evaluate_multicomponent
from machinasense.features.preprocess import ChannelScaler
from machinasense.features.quality import QualityMonitor
from machinasense.hashing import sha256_file
from machinasense.models.fusion import FusionDiagnosticModel
from machinasense.models.losses import (
    IGNORE_LABEL_INDEX,
    MaskedMultiTaskLoss,
    compute_train_class_weights,
    encode_targets,
)
from machinasense.models.stage3_runner import _eval_split_selective, _stacked
from machinasense.models.stage6_benchmark import MATRIX_CORRUPTIONS
from machinasense.models.tensor_adapter import build_multirate_tensors
from machinasense.models.trainer import seed_everything
from machinasense.robustness.corruptions import apply_corruption


def _augment_batch_with_live_quality(
    xb: torch.Tensor,
    mb: torch.Tensor,
    qb: torch.Tensor,
    rng: np.random.Generator,
    aug_prob: float = 0.65,
) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
    """Apply fast tensor-space train-only sensor corruptions & update quality features live."""
    x_out = xb.clone()
    m_out = mb.clone()
    q_out = qb.clone()
    bsz, n_ch, length = x_out.shape

    for i in range(bsz):
        if rng.random() > aug_prob:
            continue
        mode = str(rng.choice(["ch_drop", "packet_drop", "noise", "bias_drift", "burst"]))
        if mode == "ch_drop":
            k = int(rng.integers(1, max(2, n_ch // 3)))
            chs = rng.choice(n_ch, size=k, replace=False)
            for c in chs:
                x_out[i, c, :] = 0.0
                m_out[i, c, :] = False
                q_out[i, c, 0] = 0.0
                q_out[i, c, 1] = 1.0
                q_out[i, c, 3] = 1.0
        elif mode == "packet_drop":
            p = float(rng.uniform(0.1, 0.4))
            drop = torch.from_numpy(rng.random((n_ch, length)) < p)
            m_out[i] &= ~drop
            x_out[i] = torch.where(m_out[i], x_out[i], torch.zeros_like(x_out[i]))
            vf = m_out[i].float().mean(dim=-1)
            q_out[i, :, 0] = vf
            q_out[i, :, 1] = 1.0 - vf
        elif mode == "noise":
            sigma = float(rng.uniform(0.2, 0.8))
            noise = torch.from_numpy(rng.normal(0.0, sigma, size=(n_ch, length)).astype(np.float32))
            x_out[i] = torch.where(m_out[i], x_out[i] + noise, torch.zeros_like(x_out[i]))
            q_out[i, :, 4] = torch.clamp(q_out[i, :, 4] + 0.1 * sigma, 0.0, 1.0)
        elif mode == "bias_drift":
            drift_end = float(rng.uniform(0.3, 1.0))
            ramp = torch.linspace(0.0, drift_end, length).unsqueeze(0)
            x_out[i] = torch.where(m_out[i], x_out[i] + ramp, torch.zeros_like(x_out[i]))
            q_out[i, :, 4] = torch.clamp(q_out[i, :, 4] + 0.15 * drift_end, 0.0, 1.0)
        else:  # burst
            blen = max(1, int(round(float(rng.uniform(0.15, 0.45)) * length)))
            chs = rng.choice(n_ch, size=int(rng.integers(1, max(2, n_ch // 2))), replace=False)
            for c in chs:
                s0 = int(rng.integers(0, max(1, length - blen + 1)))
                m_out[i, c, s0 : s0 + blen] = False
                x_out[i, c, s0 : s0 + blen] = 0.0
                vf_burst = float(m_out[i, c].float().mean().item())
                q_out[i, c, 0] = vf_burst
                q_out[i, c, 1] = 1.0 - vf_burst
    return x_out, m_out, q_out


def run_v12_augmented_fusion(
    data_dir: Path,
    split_manifest_path: Path,
    output_dir: Path,
    *,
    seeds: tuple[int, ...] = (17, 42, 88),
    target_len: int = 60,
    epochs: int = 12,
    batch_size: int = 32,
    lr: float = 3e-3,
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
    y_raw = {
        s: {c: ds.targets.loc[getattr(split, f"{s}_ids"), c].astype(str).tolist() for c in HYDRAULIC_COMPONENTS}
        for s in ("train", "validation", "calibration", "test")
    }
    y_enc = {
        s: encode_targets({c: list(v) for c, v in y_raw[s].items()}, HYDRAULIC_CLASS_MAP)
        for s in ("train", "validation", "calibration", "test")
    }
    cw = compute_train_class_weights(y_enc["train"], HYDRAULIC_CLASS_MAP)
    y_tr_t = {c: torch.from_numpy(y_enc["train"][c]) for c in HYDRAULIC_COMPONENTS}

    t_stack: dict[str, tuple[torch.Tensor, torch.Tensor]] = {}
    q_mats: dict[str, torch.Tensor] = {}
    q_sums: dict[str, list[dict[str, Any]]] = {}
    for s_name, idxs in idx_map.items():
        sx, sm = build_multirate_tensors(sc_arr, sc_msk, HYDRAULIC_CHANNEL_ORDER, idxs, target_len=target_len)
        t_stack[s_name] = _stacked(sx, sm)
        qb, qs = qmon.score_batch(ds.channel_arrays, ds.channel_masks, idxs)
        q_mats[s_name] = torch.from_numpy(qb)
        q_sums[s_name] = qs

    te_raw_sub = {ch: ds.channel_arrays[ch][idx_map["test"]] for ch in HYDRAULIC_CHANNEL_ORDER}
    te_msk_sub = {ch: ds.channel_masks[ch][idx_map["test"]] for ch in HYDRAULIC_CHANNEL_ORDER}
    te_sc_sub = {ch: sc_arr[ch][idx_map["test"]] for ch in HYDRAULIC_CHANNEL_ORDER}
    te_sc_msk_sub = {ch: sc_msk[ch][idx_map["test"]] for ch in HYDRAULIC_CHANNEL_ORDER}
    corr_cache = {}
    for cspec in MATRIX_CORRUPTIONS:
        cx_sc, cm_sc, _ = apply_corruption(te_sc_sub, te_sc_msk_sub, cspec)
        cx_raw, cm_raw, _ = apply_corruption(te_raw_sub, te_msk_sub, cspec)
        sx_c, sm_c = build_multirate_tensors(
            cx_sc, cm_sc, HYDRAULIC_CHANNEL_ORDER, list(range(len(idx_map["test"]))), target_len=target_len
        )
        xc_t, mc_t = _stacked(sx_c, sm_c)
        qc_np, qc_s = qmon.score_batch(cx_raw, cm_raw, list(range(len(idx_map["test"]))))
        corr_cache[cspec.name] = (xc_t, mc_t, torch.from_numpy(qc_np), qc_s)

    modes = ("concat", "mask_only", "quality_gated")
    results: dict[str, dict[str, list[dict[str, Any]]]] = {
        m: {"clean": [], **{c.name: [] for c in MATRIX_CORRUPTIONS}} for m in modes
    }
    X_tr, M_tr = t_stack["train"]
    X_va, M_va = t_stack["validation"]
    X_ca, M_ca = t_stack["calibration"]
    X_te, M_te = t_stack["test"]

    for seed in seeds:
        for mode in modes:
            seed_everything(seed)
            mdl = FusionDiagnosticModel(
                X_tr.shape[1], HYDRAULIC_CLASS_MAP, mode=mode, emb_dim=16, quality_dim=6, dropout=0.15
            )
            opt = torch.optim.AdamW(mdl.parameters(), lr=lr, weight_decay=1e-4)
            crit = MaskedMultiTaskLoss(list(HYDRAULIC_COMPONENTS), class_weights=cw)
            rng = np.random.default_rng(seed + 1000)
            best_f1 = -1.0
            best_st = {k: v.detach().clone() for k, v in mdl.state_dict().items()}
            t0 = time.perf_counter()
            for _ in range(epochs):
                mdl.train()
                order = rng.permutation(X_tr.shape[0])
                for s in range(0, X_tr.shape[0], batch_size):
                    b_idx = order[s : s + batch_size]
                    xb_t, mb_t, qb_t = _augment_batch_with_live_quality(
                        X_tr[b_idx], M_tr[b_idx], q_mats["train"][b_idx], rng, aug_prob=0.65
                    )
                    opt.zero_grad(set_to_none=True)
                    lg = mdl(xb_t, mb_t, qb_t if mode == "quality_gated" else None)
                    loss, _ = crit(lg, {c: y_tr_t[c][b_idx] for c in HYDRAULIC_COMPONENTS})
                    loss.backward()
                    torch.nn.utils.clip_grad_norm_(mdl.parameters(), 2.0)
                    opt.step()
                mdl.eval()
                with torch.no_grad():
                    va_lg = mdl(X_va, M_va, q_mats["validation"] if mode == "quality_gated" else None)
                va_p = {c: softmax_np(va_lg[c].numpy()) for c in HYDRAULIC_COMPONENTS}
                f1s = [
                    float(f1_score(y_enc["validation"][c][y_enc["validation"][c] != IGNORE_LABEL_INDEX], np.argmax(va_p[c][y_enc["validation"][c] != IGNORE_LABEL_INDEX], axis=1), average="macro", zero_division=0))
                    for c in HYDRAULIC_COMPONENTS
                ]
                sc = float(np.mean(f1s))
                if sc > best_f1:
                    best_f1 = sc
                    best_st = {k: v.detach().clone() for k, v in mdl.state_dict().items()}
            _ = time.perf_counter() - t0
            mdl.load_state_dict(best_st)
            mdl.eval()

            with torch.no_grad():
                ca_lg = {c: v.numpy() for c, v in mdl(X_ca, M_ca, q_mats["calibration"] if mode == "quality_gated" else None).items()}
                te_lg = {c: v.numpy() for c, v in mdl(X_te, M_te, q_mats["test"] if mode == "quality_gated" else None).items()}
            cal = TemperatureCalibrator.fit(ca_lg, y_enc["calibration"], t_min=0.35, reg_lambda=0.01)
            ca_p = cal.transform_logits(ca_lg)
            te_p = cal.transform_logits(te_lg)
            pol, _ = SelectivePolicy.tune_on_calibration(
                ca_p, y_enc["calibration"], q_sums["calibration"], target_risk=0.05, min_coverage=0.50
            )
            ev_cl = evaluate_multicomponent(y_raw["test"], te_p, HYDRAULIC_CLASS_MAP)
            sel_cl = _eval_split_selective(te_p, y_enc["test"], q_sums["test"], pol)
            results[mode]["clean"].append(
                {"seed": seed, "f1": ev_cl["mean_macro_f1"], "aurc": sel_cl["aurc"], "cov": sel_cl["coverage"]}
            )
            for cspec in MATRIX_CORRUPTIONS:
                xc_t, mc_t, qc_t, qc_s = corr_cache[cspec.name]
                with torch.no_grad():
                    diag = mdl.forward_with_diagnostics(xc_t, mc_t, qc_t if mode == "quality_gated" else None)
                logits_c = diag["logits"]
                assert isinstance(logits_c, dict)
                pc = cal.transform_logits({c: v.numpy() for c, v in logits_c.items()})
                ec = evaluate_multicomponent(y_raw["test"], pc, HYDRAULIC_CLASS_MAP)
                sc_ev = _eval_split_selective(pc, y_enc["test"], qc_s, pol)
                results[mode][cspec.name].append(
                    {"seed": seed, "f1": ec["mean_macro_f1"], "aurc": sc_ev["aurc"], "cov": sc_ev["coverage"]}
                )

    agg: dict[str, dict[str, Any]] = {}
    for mode in modes:
        agg[mode] = {}
        for cond, rows in results[mode].items():
            agg[mode][cond] = {
                "f1_mean": float(np.mean([r["f1"] for r in rows])),
                "f1_std": float(np.std([r["f1"] for r in rows], ddof=1)) if len(rows) > 1 else 0.0,
                "aurc_mean": float(np.mean([r["aurc"] for r in rows])),
                "aurc_std": float(np.std([r["aurc"] for r in rows], ddof=1)) if len(rows) > 1 else 0.0,
                "cov_mean": float(np.mean([r["cov"] for r in rows])),
            }

    summary = {
        "protocol_id": "MSX-PROTO-2026-12-20-v1.2-quality-augmented",
        "dataset_id": ds.manifest.source_id,
        "acquisition_type": ds.manifest.acquisition_type.value,
        "split_hash": split.sha256,
        "seeds": list(seeds),
        "epochs": epochs,
        "aug_prob": 0.65,
        "generated_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "aggregated": agg,
        "per_seed": results,
    }
    out_p = output_dir / "v12_aug_summary.json"
    out_p.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    summary["summary_sha256"] = sha256_file(out_p)
    return summary
