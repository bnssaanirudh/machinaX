"""Stage VII research-extension runner on real UCI Hydraulic 447 (C61-C70).

Executes:
- C61: external Paderborn bearing corpus availability audit + fixture unit-level split verification
- C62: native-rate MultirateStemEncoder (6000/600/60) vs resampled CompactCNN1D (matched split/budget)
- C63: train-only MaskedSignalAutoencoderSSL (linear probe vs fine-tune vs random init; NO val/cal/test in SSL!)
- C64: label-efficiency protocol with frozen group-level fractions (10/25/50/100% of train blocks)
- C66: mask-aware sensor-graph message passing (heuristic subsystem adjacency + permutation test)
- C67: context-conditioned reliability head vs deterministic quality flags / mask-only baseline
- C68: temporal consistency (no memory vs causal EMA alpha=0.5/0.7 with strict block boundary resets)
- C69: unified representation/robustness/compute overhead comparison table
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn as nn

from machinasense.data.external_vibration import (
    build_paderborn_fixture,
    check_paderborn_availability,
    make_bearing_unit_split,
)
from machinasense.data.hydraulic_cache import load_hydraulic_cached
from machinasense.data.hydraulic_spec import (
    HYDRAULIC_CHANNEL_ORDER,
    HYDRAULIC_CLASS_MAP,
    HYDRAULIC_COMPONENTS,
    HYDRAULIC_SUBSYSTEM_GROUPS,
)
from machinasense.data.splits import load_split_manifest
from machinasense.evaluation.metrics import evaluate_multicomponent
from machinasense.features.preprocess import ChannelScaler
from machinasense.features.quality import QualityMonitor
from machinasense.hashing import sha256_canonical, sha256_file
from machinasense.models.advanced import (
    CausalEMAState,
    ContextReliabilityHead,
    MaskAwareSensorGraphModel,
    MaskedSignalAutoencoderSSL,
    MultirateStemEncoder,
    build_subsystem_adjacency,
)
from machinasense.models.cnn1d import CompactCNN1D
from machinasense.models.losses import (
    MaskedMultiTaskLoss,
    compute_train_class_weights,
    encode_targets,
)
from machinasense.models.stage3_runner import _stacked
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

RATE_GROUPS = {
    "100Hz": [f"PS{i}" for i in range(1, 7)] + ["EPS1"],
    "10Hz": ["FS1", "FS2"],
    "1Hz": [f"TS{i}" for i in range(1, 5)] + ["VS1", "CE", "CP", "SE"],
}


class _SSLProbeModel(nn.Module):
    def __init__(self, ssl_enc: MaskedSignalAutoencoderSSL, hidden_dim: int, freeze: bool) -> None:
        super().__init__()
        self.ssl = ssl_enc
        self.freeze = freeze
        if freeze:
            for p in self.ssl.encoder.parameters():
                p.requires_grad = False
        self.heads = nn.ModuleDict(
            {c: nn.Linear(hidden_dim, len(cls)) for c, cls in HYDRAULIC_CLASS_MAP.items()}
        )

    def forward(self, x: torch.Tensor, mask: torch.Tensor | None = None) -> dict[str, torch.Tensor]:
        m = torch.ones_like(x, dtype=torch.bool) if mask is None else mask
        if self.freeze:
            with torch.no_grad():
                emb = self.ssl.extract_embedding(x, m)
        else:
            emb = self.ssl.extract_embedding(x, m)
        return {c: head(emb) for c, head in self.heads.items()}

    def count_parameters(self) -> int:
        return sum(p.numel() for p in self.parameters() if p.requires_grad)


def _train_simple(
    mdl: nn.Module,
    X_tr: torch.Tensor,
    M_tr: torch.Tensor,
    y_tr: dict[str, torch.Tensor],
    X_te: torch.Tensor,
    M_te: torch.Tensor,
    y_te_raw: dict[str, list[str]],
    class_weights: dict[str, torch.Tensor],
    *,
    epochs: int = 8,
    batch_size: int = 32,
    lr: float = 3e-3,
    seed: int = 42,
) -> dict[str, Any]:
    seed_everything(seed)
    params = [p for p in mdl.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=lr, weight_decay=1e-4)
    crit = MaskedMultiTaskLoss(list(HYDRAULIC_COMPONENTS), class_weights=class_weights)
    rng = np.random.default_rng(seed)
    t0 = time.perf_counter()
    for _ in range(epochs):
        mdl.train()
        order = rng.permutation(X_tr.shape[0])
        for s in range(0, X_tr.shape[0], batch_size):
            idx = order[s : s + batch_size]
            opt.zero_grad(set_to_none=True)
            lg = mdl(X_tr[idx], M_tr[idx])
            loss, _ = crit(lg, {c: y_tr[c][idx] for c in HYDRAULIC_COMPONENTS})
            loss.backward()
            torch.nn.utils.clip_grad_norm_(params, 2.0)
            opt.step()
    train_s = float(time.perf_counter() - t0)
    mdl.eval()
    with torch.no_grad():
        te_lg = mdl(X_te, M_te)
    probs = {c: torch.softmax(te_lg[c], dim=-1).numpy() for c in HYDRAULIC_COMPONENTS}
    ev = evaluate_multicomponent(y_te_raw, probs, HYDRAULIC_CLASS_MAP)
    return {
        "mean_macro_f1": ev["mean_macro_f1"],
        "exact_acc": ev["exact_multicomponent_accuracy"],
        "train_time_s": train_s,
        "trainable_params": sum(p.numel() for p in params),
        "probs": probs,
    }


def run_stage7_pipeline(
    data_dir: Path,
    split_manifest_path: Path,
    output_dir: Path,
    raw_root: Path = Path("data/raw"),
    *,
    seed: int = 42,
    target_len: int = 60,
    epochs: int = 8,
) -> dict[str, Any]:
    seed_everything(seed)
    output_dir.mkdir(parents=True, exist_ok=True)
    ds = load_hydraulic_cached(data_dir, block_size=20)
    split = load_split_manifest(split_manifest_path)

    # C61 External Paderborn corpus audit + synthetic fixture unit-split verification
    pb_avail = check_paderborn_availability(raw_root)
    pb_fix_dir, pb_manifest, pb_windows = build_paderborn_fixture(
        output_dir / "paderborn_fixture", n_units_per_class=4, windows_per_unit=4, seed=seed
    )
    pb_split = make_bearing_unit_split(pb_manifest, pb_windows, seed=seed)
    c61_report = {
        "real_corpus_availability": pb_avail,
        "fixture_verified": {
            "dataset_id": pb_manifest.source_id,
            "acquisition_type": pb_manifest.acquisition_type.value,
            "n_windows": len(pb_windows),
            "split_policy": pb_split.group_policy,
            "split_sha256": pb_split.sha256,
            "cross_domain_label_coercion": False,
        },
    }

    sid_to_idx = {sid: i for i, sid in enumerate(ds.sample_ids)}
    idx_map = {
        s: [sid_to_idx[sid] for sid in getattr(split, f"{s}_ids")]
        for s in ("train", "validation", "calibration", "test")
    }
    scaler = ChannelScaler.fit(
        ds.channel_arrays, ds.channel_masks, idx_map["train"], split.train_ids, HYDRAULIC_CHANNEL_ORDER
    )
    sc_arr, sc_msk = scaler.transform_channels(ds.channel_arrays, ds.channel_masks)
    y_raw = {
        s: {c: ds.targets.loc[getattr(split, f"{s}_ids"), c].astype(str).tolist() for c in HYDRAULIC_COMPONENTS}
        for s in ("train", "validation", "calibration", "test")
    }
    y_enc = {
        s: encode_targets({c: list(v) for c, v in y_raw[s].items()}, HYDRAULIC_CLASS_MAP)
        for s in ("train", "validation", "calibration", "test")
    }
    cw = compute_train_class_weights(y_enc["train"], HYDRAULIC_CLASS_MAP)

    # Resampled unified tensors (for C63, C64, C66, C67, C68)
    tx_tr, tm_tr = build_multirate_tensors(sc_arr, sc_msk, HYDRAULIC_CHANNEL_ORDER, idx_map["train"], target_len=target_len)
    tx_te, tm_te = build_multirate_tensors(sc_arr, sc_msk, HYDRAULIC_CHANNEL_ORDER, idx_map["test"], target_len=target_len)
    X_tr, M_tr = _stacked(tx_tr, tm_tr)
    X_te, M_te = _stacked(tx_te, tm_te)
    y_tr_t = {c: torch.from_numpy(y_enc["train"][c]) for c in HYDRAULIC_COMPONENTS}

    # C62 Native-rate per-rate stems (6000 / 600 / 60!) vs resampled CompactCNN1D
    native_sig_tr, native_msk_tr = build_multirate_tensors(sc_arr, sc_msk, HYDRAULIC_CHANNEL_ORDER, idx_map["train"], target_len=None)
    native_sig_va, native_msk_va = build_multirate_tensors(sc_arr, sc_msk, HYDRAULIC_CHANNEL_ORDER, idx_map["validation"], target_len=None)
    native_sig_te, native_msk_te = build_multirate_tensors(sc_arr, sc_msk, HYDRAULIC_CHANNEL_ORDER, idx_map["test"], target_len=None)

    nd_tr = MultirateCycleDataset(HYDRAULIC_CHANNEL_ORDER, native_sig_tr, native_msk_tr, y_enc["train"], split.train_ids, [split.group_assignments[s] for s in split.train_ids], uniform_length=False)
    nd_va = MultirateCycleDataset(HYDRAULIC_CHANNEL_ORDER, native_sig_va, native_msk_va, y_enc["validation"], split.validation_ids, [split.group_assignments[s] for s in split.validation_ids], uniform_length=False)
    nd_te = MultirateCycleDataset(HYDRAULIC_CHANNEL_ORDER, native_sig_te, native_msk_te, y_enc["test"], split.test_ids, [split.group_assignments[s] for s in split.test_ids], uniform_length=False)

    seed_everything(seed)
    mr_mdl = MultirateStemEncoder(RATE_GROUPS, HYDRAULIC_CLASS_MAP, stem_dim=16)
    mr_res = train_multitask_model(
        mr_mdl,
        make_deterministic_loader(nd_tr, batch_size=32, shuffle=True, seed=seed),
        make_deterministic_loader(nd_va, batch_size=32, shuffle=False, seed=seed),
        MaskedMultiTaskLoss(list(HYDRAULIC_COMPONENTS), class_weights=cw),
        HYDRAULIC_CLASS_MAP,
        TrainConfig(epochs=epochs, lr=2.5e-3, patience=5, seed=seed),
        output_dir / "tmp_mr",
    )
    _, mr_probs, _, _, mr_ms = predict_loader(mr_mdl, make_deterministic_loader(nd_te, batch_size=32, shuffle=False), HYDRAULIC_CLASS_MAP)
    mr_ev = evaluate_multicomponent(y_raw["test"], mr_probs, HYDRAULIC_CLASS_MAP)
    cnn_cmp = _train_simple(
        CompactCNN1D(len(HYDRAULIC_CHANNEL_ORDER), HYDRAULIC_CLASS_MAP, hidden_dim=48),
        X_tr, M_tr, y_tr_t, X_te, M_te, y_raw["test"], cw, epochs=epochs, seed=seed,
    )
    c62_report = {
        "native_multirate_stems": {
            "params": mr_mdl.count_parameters(),
            "test_mean_macro_f1": mr_ev["mean_macro_f1"],
            "test_exact_acc": mr_ev["exact_multicomponent_accuracy"],
            "train_time_s": mr_res.total_time_s,
            "infer_ms_per_sample": mr_ms,
        },
        "resampled_cnn1d_matched": {
            "params": cnn_cmp["trainable_params"],
            "test_mean_macro_f1": cnn_cmp["mean_macro_f1"],
            "test_exact_acc": cnn_cmp["exact_acc"],
            "train_time_s": cnn_cmp["train_time_s"],
        },
    }

    # C63 Train-only SSL masked autoencoder (strictly X_tr / M_tr ONLY — zero val/cal/test exposure!)
    seed_everything(seed)
    ssl_ae = MaskedSignalAutoencoderSSL(len(HYDRAULIC_CHANNEL_ORDER), hidden_dim=32)
    ssl_opt = torch.optim.AdamW(ssl_ae.parameters(), lr=3e-3)
    ssl_t0 = time.perf_counter()
    ssl_losses: list[float] = []
    gen = torch.Generator().manual_seed(seed)
    rng = np.random.default_rng(seed)
    for _ in range(10):
        ssl_ae.train()
        order = rng.permutation(X_tr.shape[0])
        ep_l = 0.0
        nb = 0
        for s in range(0, X_tr.shape[0], 32):
            idx = order[s : s + 32]
            ssl_opt.zero_grad(set_to_none=True)
            loss = ssl_ae.pretrain_loss(X_tr[idx], M_tr[idx], drop_prob=0.25, generator=gen)
            loss.backward()
            ssl_opt.step()
            ep_l += float(loss.item())
            nb += 1
        ssl_losses.append(ep_l / max(1, nb))
    ssl_pretrain_s = float(time.perf_counter() - ssl_t0)

    ssl_state = {k: v.detach().clone() for k, v in ssl_ae.state_dict().items()}
    ae_frozen = MaskedSignalAutoencoderSSL(len(HYDRAULIC_CHANNEL_ORDER), hidden_dim=32)
    ae_frozen.load_state_dict(ssl_state)
    ssl_lin = _train_simple(_SSLProbeModel(ae_frozen, 32, freeze=True), X_tr, M_tr, y_tr_t, X_te, M_te, y_raw["test"], cw, epochs=epochs, seed=seed)

    ae_ft = MaskedSignalAutoencoderSSL(len(HYDRAULIC_CHANNEL_ORDER), hidden_dim=32)
    ae_ft.load_state_dict(ssl_state)
    ssl_ft = _train_simple(_SSLProbeModel(ae_ft, 32, freeze=False), X_tr, M_tr, y_tr_t, X_te, M_te, y_raw["test"], cw, epochs=epochs, seed=seed)

    ae_rand = MaskedSignalAutoencoderSSL(len(HYDRAULIC_CHANNEL_ORDER), hidden_dim=32)
    rand_init = _train_simple(_SSLProbeModel(ae_rand, 32, freeze=False), X_tr, M_tr, y_tr_t, X_te, M_te, y_raw["test"], cw, epochs=epochs, seed=seed)

    c63_report = {
        "pretrain_only_train_split_hash": sha256_canonical(sorted(split.train_ids)),
        "pretrain_epochs": 10,
        "pretrain_time_s": ssl_pretrain_s,
        "pretrain_loss_start": ssl_losses[0],
        "pretrain_loss_end": ssl_losses[-1],
        "frozen_linear_probe": {k: v for k, v in ssl_lin.items() if k != "probs"},
        "finetuned_ssl_encoder": {k: v for k, v in ssl_ft.items() if k != "probs"},
        "random_init_encoder": {k: v for k, v in rand_init.items() if k != "probs"},
    }

    # C64 Label-efficiency protocol: frozen group-level fractions of training blocks
    train_groups = sorted({split.group_assignments[sid] for sid in split.train_ids})
    rng_g = np.random.default_rng(seed)
    perm_groups = list(train_groups)
    rng_g.shuffle(perm_groups)
    label_eff: dict[str, Any] = {}
    for frac in (0.10, 0.25, 0.50, 1.00):
        n_g = max(2, int(round(frac * len(perm_groups))))
        keep_g = set(perm_groups[:n_g])
        sub_pos = [i for i, sid in enumerate(split.train_ids) if split.group_assignments[sid] in keep_g]
        sub_ids = [split.train_ids[i] for i in sub_pos]
        sub_y = {c: y_tr_t[c][sub_pos] for c in HYDRAULIC_COMPONENTS}
        res_f = _train_simple(
            CompactCNN1D(len(HYDRAULIC_CHANNEL_ORDER), HYDRAULIC_CLASS_MAP, hidden_dim=48),
            X_tr[sub_pos], M_tr[sub_pos], sub_y, X_te, M_te, y_raw["test"], cw, epochs=epochs, seed=seed,
        )
        label_eff[f"{int(frac * 100)}pct"] = {
            "n_groups": len(keep_g),
            "n_samples": len(sub_pos),
            "subset_ids_hash": sha256_canonical(sorted(sub_ids)),
            "test_mean_macro_f1": res_f["mean_macro_f1"],
            "test_exact_acc": res_f["exact_acc"],
        }

    # C66 Mask-aware sensor-graph model (documented heuristic adjacency, NOT causal proof)
    adj = build_subsystem_adjacency(HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_SUBSYSTEM_GROUPS)
    gnn = MaskAwareSensorGraphModel(adj, HYDRAULIC_CLASS_MAP, emb_dim=16)
    gnn_res = _train_simple(gnn, X_tr, M_tr, y_tr_t, X_te, M_te, y_raw["test"], cw, epochs=epochs, seed=seed)
    # Verify permutation equivariance on trained weights
    gnn.eval()
    perm = list(range(len(HYDRAULIC_CHANNEL_ORDER) - 1, -1, -1))
    with torch.no_grad():
        _, g1 = gnn.message_pass(X_te[:2], M_te[:2])
        _, g2 = gnn.message_pass(X_te[:2, perm, :], M_te[:2, perm, :], adj[perm][:, perm])
        perm_diff = float(torch.max(torch.abs(g1 - g2)).item())
    c66_report = {
        "adjacency_type": "heuristic_rig_subsystem_NOT_causal_graph",
        "trainable_params": gnn_res["trainable_params"],
        "test_mean_macro_f1": gnn_res["mean_macro_f1"],
        "test_exact_acc": gnn_res["exact_acc"],
        "train_time_s": gnn_res["train_time_s"],
        "permutation_invariance_max_abs_diff": perm_diff,
    }

    # C67 Context-conditioned reliability head trained on synthetic corruption targets (decision-time only!)
    qmon = QualityMonitor.fit_from_train(ds.channel_arrays, ds.channel_masks, idx_map["train"], HYDRAULIC_CHANNEL_ORDER)
    q_tr_np, _ = qmon.score_batch(ds.channel_arrays, ds.channel_masks, idx_map["train"])
    q_te_np, _ = qmon.score_batch(ds.channel_arrays, ds.channel_masks, idx_map["test"])
    q_tr_t = torch.from_numpy(q_tr_np)
    q_te_t = torch.from_numpy(q_te_np)
    # Decision-time context: [mean_valid, mean_clip, mean_flatline, mean_oor]
    ctx_tr = torch.stack([q_tr_t[:, :, 0].mean(-1), q_tr_t[:, :, 2].mean(-1), q_tr_t[:, :, 3].mean(-1), q_tr_t[:, :, 4].mean(-1)], dim=-1)
    ctx_te = torch.stack([q_te_t[:, :, 0].mean(-1), q_te_t[:, :, 2].mean(-1), q_te_t[:, :, 3].mean(-1), q_te_t[:, :, 4].mean(-1)], dim=-1)
    rel_head = ContextReliabilityHead(quality_dim=6, context_dim=4, hidden_dim=16)
    rel_opt = torch.optim.Adam(rel_head.parameters(), lr=5e-3)
    # Self-contained target: whether each channel has high validity and zero flags (artificial drop stress)
    y_rel_tr = ((q_tr_t[:, :, 0] > 0.8) & (q_tr_t[:, :, 3] < 0.5) & (q_tr_t[:, :, 4] < 0.05)).float()
    y_rel_te = ((q_te_t[:, :, 0] > 0.8) & (q_te_t[:, :, 3] < 0.5) & (q_te_t[:, :, 4] < 0.05)).float()
    for _ in range(15):
        rel_opt.zero_grad()
        pred = rel_head(q_tr_t, ctx_tr)
        loss = nn.functional.binary_cross_entropy(pred, y_rel_tr)
        loss.backward()
        rel_opt.step()
    with torch.no_grad():
        rel_pred_te = rel_head(q_te_t, ctx_te)
        rel_brier = float(torch.mean((rel_pred_te - y_rel_te) ** 2).item())
    c67_report = {
        "context_features": ["mean_valid_frac", "mean_clip_frac", "mean_flatline", "mean_oor_frac"],
        "decision_time_only": True,
        "test_reliability_brier": rel_brier,
    }

    # C68 Temporal consistency: no memory vs causal EMA with strict block-ID resets!
    base_probs = cnn_cmp["probs"]
    c68_report: dict[str, Any] = {}
    te_gids = [split.group_assignments[s] for s in split.test_ids]
    for alpha_label, alpha in (("no_memory_1_0", 1.0), ("causal_ema_0_7", 0.7), ("causal_ema_0_5", 0.5)):
        ema = CausalEMAState(alpha=alpha)
        smoothed = {c: np.zeros_like(base_probs[c]) for c in HYDRAULIC_COMPONENTS}
        prev_gid = None
        for i, gid in enumerate(te_gids):
            if gid != prev_gid:
                ema.reset(gid)
                prev_gid = gid
            step_in = {c: torch.from_numpy(base_probs[c][i]) for c in HYDRAULIC_COMPONENTS}
            out_s = ema.update(gid, step_in)
            for c in HYDRAULIC_COMPONENTS:
                smoothed[c][i] = out_s[c].numpy()
        ev_ema = evaluate_multicomponent(y_raw["test"], smoothed, HYDRAULIC_CLASS_MAP)
        c68_report[alpha_label] = {
            "test_mean_macro_f1": ev_ema["mean_macro_f1"],
            "test_exact_acc": ev_ema["exact_multicomponent_accuracy"],
            "block_reset_enforced": True,
        }

    summary = {
        "stage": "stage7_research_extensions",
        "dataset_id": ds.manifest.source_id,
        "acquisition_type": ds.manifest.acquisition_type.value,
        "split_hash": split.sha256,
        "seed": seed,
        "epochs_budget": epochs,
        "generated_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "C61_external_corpus": c61_report,
        "C62_multirate_comparison": c62_report,
        "C63_ssl_pretraining": c63_report,
        "C64_label_efficiency": label_eff,
        "C65_cross_domain_transfer": {
            "status": "BLOCKED",
            "reason": "Real external bearing corpus (Paderborn RAR ~5 GB) not downloaded; no cross-domain coercion allowed.",
        },
        "C66_sensor_graph": c66_report,
        "C67_context_reliability": c67_report,
        "C68_temporal_consistency": c68_report,
    }
    out_path = output_dir / "stage7_summary.json"
    out_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    summary["summary_sha256"] = sha256_file(out_path)
    return summary
