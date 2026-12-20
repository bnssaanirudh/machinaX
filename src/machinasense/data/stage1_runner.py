"""Reproducible Stage I runner (C05-C08, Gate G1, notebooks N01/N02)."""

from __future__ import annotations

import json
import platform
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import sklearn

from machinasense import __version__
from machinasense.data.audit import run_hydraulic_audit, write_audit_report
from machinasense.data.hydraulic_download import build_hydraulic_fixture
from machinasense.data.hydraulic_parser import parse_hydraulic_dataset
from machinasense.data.hydraulic_spec import (
    HYDRAULIC_CHANNEL_ORDER,
    HYDRAULIC_CLASS_MAP,
    HYDRAULIC_COMPONENTS,
)
from machinasense.data.splits import (
    assert_no_split_leakage,
    make_blocked_split,
    save_split_manifest,
    split_support_summary,
)
from machinasense.evaluation.metrics import evaluate_multicomponent
from machinasense.features.preprocess import (
    ChannelScaler,
    TabularPreprocessor,
    extract_statistical_features,
)
from machinasense.hashing import sha256_file
from machinasense.models.classical import MultiComponentClassicalModel

OPTIMAL_HYDRAULIC_CLASSES = {
    "cooler_condition": "100",
    "valve_condition": "100",
    "pump_leakage": "0",
    "hydraulic_accumulator": "130",
}


def run_stage1_pipeline(
    data_dir: Path,
    output_dir: Path,
    *,
    block_size: int = 20,
    guard_gap: int = 2,
    seed: int = 42,
    baseline_models: tuple[str, ...] = (
        "majority",
        "logistic_regression",
        "random_forest",
        "gradient_boosting",
    ),
    create_fixture_if_missing: bool = False,
) -> dict[str, Any]:
    """Run C05 audit, C06 frozen split, C07 train-only features, C08 classical baselines."""
    if create_fixture_if_missing and not (data_dir / "profile.txt").is_file():
        build_hydraulic_fixture(data_dir, n_cycles=120, seed=seed, rate_scale=0.1)

    output_dir.mkdir(parents=True, exist_ok=True)
    ds = parse_hydraulic_dataset(data_dir, verify_hashes=True, block_size=block_size)

    # C05 Exploratory audit
    audit = run_hydraulic_audit(ds)
    audit_json = output_dir / "data_audit.json"
    audit_md = output_dir / "data_audit.md"
    write_audit_report(audit, audit_json, audit_md)

    # C06 Frozen deterministic blocked split with guard gaps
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
    assert_no_split_leakage(split, sample_order=ds.sample_ids)
    split_path = save_split_manifest(split, output_dir / "split_manifest.json")
    support = split_support_summary(split, ds.targets, list(HYDRAULIC_COMPONENTS))
    support_path = output_dir / "split_support.json"
    support_path.write_text(json.dumps(support, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    # C07 Train-only scaling + statistical feature extraction
    sid_to_idx = {sid: i for i, sid in enumerate(ds.sample_ids)}
    idx_map = {
        "train": [sid_to_idx[s] for s in split.train_ids],
        "validation": [sid_to_idx[s] for s in split.validation_ids],
        "calibration": [sid_to_idx[s] for s in split.calibration_ids],
        "test": [sid_to_idx[s] for s in split.test_ids],
    }

    scaler = ChannelScaler.fit(
        ds.channel_arrays,
        ds.channel_masks,
        idx_map["train"],
        split.train_ids,
        HYDRAULIC_CHANNEL_ORDER,
    )
    sc_arr, sc_msk = scaler.transform_channels(ds.channel_arrays, ds.channel_masks)

    feats: dict[str, np.ndarray] = {}
    feat_names: list[str] = []
    for s_name, idxs in idx_map.items():
        X_s, feat_names = extract_statistical_features(sc_arr, sc_msk, HYDRAULIC_CHANNEL_ORDER, idxs)
        feats[s_name] = X_s

    tab_prep = TabularPreprocessor.fit(feats["train"], feat_names, split.train_ids)
    X_norm = {s_name: tab_prep.transform(X_s) for s_name, X_s in feats.items()}

    y_by_split = {
        s_name: {
            c: ds.targets.loc[getattr(split, f"{s_name}_ids"), c].astype(str).tolist()
            for c in HYDRAULIC_COMPONENTS
        }
        for s_name in ("train", "validation", "calibration", "test")
    }

    # C08 Classical baselines selected on train/validation ONLY; test evaluated once
    results: dict[str, Any] = {}
    preds_dir = output_dir / "predictions"
    preds_dir.mkdir(parents=True, exist_ok=True)
    artifact_hashes: dict[str, str] = {
        "data_audit.json": sha256_file(audit_json),
        "split_manifest.json": sha256_file(split_path),
        "split_support.json": sha256_file(support_path),
    }

    for model_name in baseline_models:
        mdl = MultiComponentClassicalModel(model_name, HYDRAULIC_CLASS_MAP, seed=seed)
        mdl.fit_select(X_norm["train"], y_by_split["train"], X_norm["validation"], y_by_split["validation"])

        model_summary: dict[str, Any] = {
            "selected_params": mdl.selected_params,
            "val_selection_macro_f1": mdl.val_macro_f1,
            "fit_time_s": mdl.fit_time_s,
            "splits": {},
        }
        for s_name in ("validation", "calibration", "test"):
            t0 = time.perf_counter()
            probs = mdl.predict_proba(X_norm[s_name])
            lat_ms = (time.perf_counter() - t0) * 1000.0 / max(1, len(idx_map[s_name]))
            preds = {
                comp: [HYDRAULIC_CLASS_MAP[comp][int(i)] for i in np.argmax(p, axis=1)]
                for comp, p in probs.items()
            }
            metrics = evaluate_multicomponent(
                y_by_split[s_name],
                probs,
                HYDRAULIC_CLASS_MAP,
                y_pred_by_comp=preds,
                optimal_class_by_comp=OPTIMAL_HYDRAULIC_CLASSES,
            )
            metrics["mean_inference_ms_per_sample"] = float(lat_ms)
            model_summary["splits"][s_name] = metrics

            # Preserve per-sample predictions JSONL
            s_ids = getattr(split, f"{s_name}_ids")
            out_jsonl = preds_dir / f"{model_name}_{s_name}_seed{seed}.jsonl"
            lines: list[str] = []
            for row_i, sid in enumerate(s_ids):
                row_obj = {
                    "sample_id": sid,
                    "work_unit_id": f"wu_{sid}",
                    "group_id": split.group_assignments.get(sid, "unknown"),
                    "split": s_name,
                    "model": model_name,
                    "seed": seed,
                    "y_true": {c: y_by_split[s_name][c][row_i] for c in HYDRAULIC_COMPONENTS},
                    "y_pred": {c: preds[c][row_i] for c in HYDRAULIC_COMPONENTS},
                    "probabilities": {
                        c: {
                            cls_name: float(probs[c][row_i, cls_j])
                            for cls_j, cls_name in enumerate(HYDRAULIC_CLASS_MAP[c])
                        }
                        for c in HYDRAULIC_COMPONENTS
                    },
                    "abstain": False,
                    "reason_codes": [],
                    "metadata": {
                        "stable_flag": int(ds.targets.loc[sid, "stable_flag"]),
                        "acquisition_type": ds.manifest.acquisition_type.value,
                    },
                }
                lines.append(json.dumps(row_obj, sort_keys=True))
            out_jsonl.write_text("\n".join(lines) + "\n", encoding="utf-8")
            artifact_hashes[f"predictions/{out_jsonl.name}"] = sha256_file(out_jsonl)

        results[model_name] = model_summary

    summary = {
        "stage": "stage1_classical_baselines",
        "dataset_id": ds.manifest.source_id,
        "acquisition_type": ds.manifest.acquisition_type.value,
        "manifest_digest": ds.manifest.digest(),
        "split_hash": split.sha256,
        "scaler_hash": scaler.fit_hash(),
        "tabular_preprocessor_hash": tab_prep.fit_hash(),
        "seed": seed,
        "block_size": block_size,
        "guard_gap": guard_gap,
        "n_features": len(feat_names),
        "environment": {
            "machinasense_version": __version__,
            "python": platform.python_version(),
            "platform": platform.platform(),
            "sklearn": sklearn.__version__,
            "numpy": np.__version__,
        },
        "generated_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "baselines": results,
        "artifact_hashes": artifact_hashes,
        "disclaimer": (
            "Synthetic fixture metrics verify code paths only and are NOT real-world performance."
            if ds.manifest.acquisition_type.value == "synthetic_fixture"
            else "Experimental hydraulic lab test-rig results (not field-fleet validation)."
        ),
    }
    summary_path = output_dir / "stage1_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return summary
