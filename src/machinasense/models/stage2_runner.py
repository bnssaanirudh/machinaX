"""Reproducible Stage II runner (C11-C17): 1D-CNN, GRU, causal TCN on real UCI 447 or fixture."""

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
from machinasense.data.hydraulic_cache import load_hydraulic_cached
from machinasense.data.hydraulic_spec import (
    HYDRAULIC_CHANNEL_ORDER,
    HYDRAULIC_CLASS_MAP,
    HYDRAULIC_COMPONENTS,
)
from machinasense.data.splits import (
    load_split_manifest,
    make_blocked_split,
    save_split_manifest,
)
from machinasense.evaluation.error_analysis import run_error_analysis
from machinasense.evaluation.metrics import evaluate_multicomponent
from machinasense.features.preprocess import ChannelScaler
from machinasense.hashing import sha256_file
from machinasense.models.cnn1d import CompactCNN1D
from machinasense.models.losses import (
    MaskedMultiTaskLoss,
    compute_train_class_weights,
    encode_targets,
)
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

OPTIMAL_HYDRAULIC_CLASSES = {
    "cooler_condition": "100",
    "valve_condition": "100",
    "pump_leakage": "0",
    "hydraulic_accumulator": "130",
}


def _build_model(arch: str, in_channels: int, class_map: dict[str, list[str]]) -> torch.nn.Module:
    if arch == "cnn1d":
        return CompactCNN1D(in_channels, class_map, hidden_dim=48, dropout=0.15)
    if arch == "gru":
        return CompactGRU(in_channels, class_map, hidden_dim=48, num_layers=1, dropout=0.15)
    if arch == "tcn":
        return CompactTCN(in_channels, class_map, hidden_dim=40, kernel_size=3, dilations=(1, 2, 4), dropout=0.15)
    raise ValueError(f"Unknown Stage II architecture '{arch}'")


def run_stage2_pipeline(
    data_dir: Path,
    output_dir: Path,
    *,
    split_manifest_path: Path | None = None,
    block_size: int = 20,
    guard_gap: int = 2,
    target_len: int = 120,
    epochs: int = 20,
    batch_size: int = 32,
    lr: float = 2.5e-3,
    patience: int = 6,
    seed: int = 42,
    architectures: tuple[str, ...] = ("cnn1d", "gru", "tcn"),
) -> dict[str, Any]:
    """Train and evaluate compact neural models on frozen blocked split (train-only scaling)."""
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
        save_split_manifest(split, output_dir / "split_manifest.json")

    sid_to_idx = {sid: i for i, sid in enumerate(ds.sample_ids)}
    idx_map = {
        s: [sid_to_idx[sid] for sid in getattr(split, f"{s}_ids")]
        for s in ("train", "validation", "calibration", "test")
    }

    scaler = ChannelScaler.fit(
        ds.channel_arrays, ds.channel_masks, idx_map["train"], split.train_ids, HYDRAULIC_CHANNEL_ORDER
    )
    sc_arr, sc_msk = scaler.transform_channels(ds.channel_arrays, ds.channel_masks)

    datasets: dict[str, MultirateCycleDataset] = {}
    loaders = {}
    raw_y_by_split: dict[str, dict[str, list[str]]] = {}
    for s_name, idxs in idx_map.items():
        sig, msk = build_multirate_tensors(sc_arr, sc_msk, HYDRAULIC_CHANNEL_ORDER, idxs, target_len=target_len)
        sids = getattr(split, f"{s_name}_ids")
        gids = [split.group_assignments.get(sid, "unknown") for sid in sids]
        raw_y = {c: ds.targets.loc[sids, c].astype(str).tolist() for c in HYDRAULIC_COMPONENTS}
        raw_y_by_split[s_name] = raw_y
        enc_y = encode_targets({c: list(v) for c, v in raw_y.items()}, HYDRAULIC_CLASS_MAP)
        dset = MultirateCycleDataset(
            HYDRAULIC_CHANNEL_ORDER, sig, msk, enc_y, sids, gids, uniform_length=True
        )
        datasets[s_name] = dset
        loaders[s_name] = make_deterministic_loader(
            dset, batch_size=batch_size, shuffle=(s_name == "train"), seed=seed
        )

    y_tr_enc = datasets["train"].targets
    class_weights = compute_train_class_weights(y_tr_enc, HYDRAULIC_CLASS_MAP)

    preds_dir = output_dir / "predictions"
    preds_dir.mkdir(parents=True, exist_ok=True)
    model_results: dict[str, Any] = {}
    artifact_hashes: dict[str, str] = {}

    for arch in architectures:
        seed_everything(seed)
        model = _build_model(arch, len(HYDRAULIC_CHANNEL_ORDER), HYDRAULIC_CLASS_MAP)
        criterion = MaskedMultiTaskLoss(list(HYDRAULIC_COMPONENTS), class_weights=class_weights)
        ckpt_dir = output_dir / "checkpoints" / f"{arch}_seed{seed}"
        t_cfg = TrainConfig(
            epochs=epochs, lr=lr, weight_decay=1e-4, patience=patience, seed=seed, device="cpu"
        )
        tr_res = train_multitask_model(
            model, loaders["train"], loaders["validation"], criterion, HYDRAULIC_CLASS_MAP, t_cfg, ckpt_dir
        )

        # Save scaler metadata alongside checkpoint for serving
        scaler_path = ckpt_dir / "scaler.json"
        scaler_path.write_text(json.dumps(scaler.to_dict(), indent=2) + "\n", encoding="utf-8")

        # Measure batch-1 CPU inference latency (10 warmup, 50 timed)
        model.eval()
        sample_x = torch.from_numpy(
            np.stack([datasets["test"].signals[ch][0] for ch in HYDRAULIC_CHANNEL_ORDER], axis=0)
        ).unsqueeze(0)
        sample_m = torch.from_numpy(
            np.stack([datasets["test"].masks[ch][0] for ch in HYDRAULIC_CHANNEL_ORDER], axis=0)
        ).unsqueeze(0)
        with torch.no_grad():
            for _ in range(5):
                _ = model(sample_x, sample_m)
            lats = []
            for _ in range(25):
                t0 = time.perf_counter()
                _ = model(sample_x, sample_m)
                lats.append((time.perf_counter() - t0) * 1000.0)

        split_metrics: dict[str, Any] = {}
        error_report: dict[str, Any] = {}
        for s_name in ("validation", "calibration", "test"):
            logits_np, probs_np, _, sids, batch_ms = predict_loader(
                model, loaders[s_name], HYDRAULIC_CLASS_MAP, device="cpu"
            )
            preds_str = {
                c: [HYDRAULIC_CLASS_MAP[c][int(i)] for i in np.argmax(probs_np[c], axis=1)]
                for c in HYDRAULIC_COMPONENTS
            }
            metrics = evaluate_multicomponent(
                raw_y_by_split[s_name],
                probs_np,
                HYDRAULIC_CLASS_MAP,
                y_pred_by_comp=preds_str,
                optimal_class_by_comp=OPTIMAL_HYDRAULIC_CLASSES,
            )
            metrics["batch_ms_per_sample"] = float(batch_ms)
            split_metrics[s_name] = metrics

            # Save logits (.npz) for Stage III calibration / conformal without retraining
            npz_path = preds_dir / f"{arch}_{s_name}_seed{seed}_logits.npz"
            np.savez(npz_path, **logits_np)  # type: ignore[arg-type]

            out_jsonl = preds_dir / f"{arch}_{s_name}_seed{seed}.jsonl"
            lines = []
            for r_i, sid in enumerate(sids):
                row_obj = {
                    "sample_id": sid,
                    "work_unit_id": f"wu_{sid}",
                    "group_id": split.group_assignments.get(sid, "unknown"),
                    "split": s_name,
                    "model": arch,
                    "seed": seed,
                    "y_true": {c: raw_y_by_split[s_name][c][r_i] for c in HYDRAULIC_COMPONENTS},
                    "y_pred": {c: preds_str[c][r_i] for c in HYDRAULIC_COMPONENTS},
                    "probabilities": {
                        c: {
                            cls_name: float(probs_np[c][r_i, cls_j])
                            for cls_j, cls_name in enumerate(HYDRAULIC_CLASS_MAP[c])
                        }
                        for c in HYDRAULIC_COMPONENTS
                    },
                    "abstain": False,
                    "reason_codes": [],
                    "metadata": {
                        "stable_flag": int(str(ds.targets.loc[sid, "stable_flag"])),
                        "acquisition_type": ds.manifest.acquisition_type.value,
                    },
                }
                lines.append(json.dumps(row_obj, sort_keys=True))
            out_jsonl.write_text("\n".join(lines) + "\n", encoding="utf-8")
            artifact_hashes[f"predictions/{out_jsonl.name}"] = sha256_file(out_jsonl)

            if s_name == "test":
                rows_parsed = [json.loads(line) for line in lines]
                error_report = run_error_analysis(rows_parsed, list(HYDRAULIC_COMPONENTS), split_name="test")

        # Save error report
        err_path = output_dir / f"error_analysis_{arch}_seed{seed}.json"
        err_path.write_text(json.dumps(error_report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        artifact_hashes[err_path.name] = sha256_file(err_path)

        ckpt_file = Path(tr_res.best_checkpoint_path)
        model_results[arch] = {
            "param_count": int(model.count_parameters()),  # type: ignore[operator]
            "best_epoch": tr_res.best_epoch,
            "best_val_macro_f1": tr_res.best_val_macro_f1,
            "train_time_s": tr_res.total_time_s,
            "cpu_batch1_latency_ms_p50": float(np.percentile(lats, 50)),
            "cpu_batch1_latency_ms_p95": float(np.percentile(lats, 95)),
            "checkpoint_path": str(ckpt_file),
            "checkpoint_sha256": sha256_file(ckpt_file) if ckpt_file.is_file() else "",
            "history": tr_res.history,
            "splits": split_metrics,
            "test_metrics": split_metrics["test"],
        }

    summary = {
        "stage": "stage2_deep_mvp",
        "dataset_id": ds.manifest.source_id,
        "acquisition_type": ds.manifest.acquisition_type.value,
        "manifest_digest": ds.manifest.digest(),
        "split_hash": split.sha256,
        "scaler_hash": scaler.fit_hash(),
        "target_len": target_len,
        "epochs_budget": epochs,
        "lr": lr,
        "batch_size": batch_size,
        "seed": seed,
        "environment": {
            "machinasense_version": __version__,
            "python": platform.python_version(),
            "torch": torch.__version__,
            "platform": platform.platform(),
        },
        "generated_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "models": model_results,
        "artifact_hashes": artifact_hashes,
        "disclaimer": (
            "Synthetic fixture smoke only — NOT real-world performance."
            if ds.manifest.acquisition_type.value == "synthetic_fixture"
            else "Experimental hydraulic lab test-rig results (not field-fleet validation)."
        ),
    }
    (output_dir / "stage2_summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return summary


def run_stage2_smoke(
    data_dir: Path,
    output_dir: Path,
    *,
    epochs: int = 3,
    seed: int = 42,
) -> dict[str, Any]:
    return run_stage2_pipeline(
        data_dir,
        output_dir,
        block_size=10,
        guard_gap=1,
        target_len=60,
        epochs=epochs,
        batch_size=16,
        patience=3,
        seed=seed,
        architectures=("cnn1d", "gru", "tcn"),
    )
