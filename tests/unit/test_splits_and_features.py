"""Tests for blocked splits, guard gaps, audit, train-only preprocessing, and baselines (C05-C09)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from machinasense.data.audit import run_hydraulic_audit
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
    make_group_split,
)
from machinasense.features.preprocess import (
    ChannelScaler,
    TabularPreprocessor,
    extract_statistical_features,
)
from machinasense.models.classical import MultiComponentClassicalModel


def test_audit_split_preprocess_and_leakage_guards(tmp_path: Path) -> None:
    d_dir, manifest = build_hydraulic_fixture(tmp_path / "fix", n_cycles=120, seed=42, rate_scale=0.1)
    ds = parse_hydraulic_dataset(d_dir, manifest, verify_hashes=True)

    audit = run_hydraulic_audit(ds)
    assert audit["n_cycles"] == 120
    assert audit["n_channels"] == 17
    assert audit["n_exact_duplicate_groups"] == 0

    split = make_blocked_split(
        ds.manifest.source_id,
        ds.manifest.digest(),
        ds.sample_ids,
        ds.targets,
        list(HYDRAULIC_COMPONENTS),
        block_size=10,
        guard_gap=1,
        seed=42,
    )
    assert_no_split_leakage(split, sample_order=ds.sample_ids)

    # Confirm reproducibility
    split2 = make_blocked_split(
        ds.manifest.source_id,
        ds.manifest.digest(),
        ds.sample_ids,
        ds.targets,
        list(HYDRAULIC_COMPONENTS),
        block_size=10,
        guard_gap=1,
        seed=42,
    )
    assert split.sha256 == split2.sha256

    # Confirm duplicate raw digest leakage is caught
    with pytest.raises(AssertionError, match="Duplicate raw recording leakage"):
        fake_digests = {split.train_ids[0]: "same_raw", split.test_ids[0]: "same_raw"}
        assert_no_split_leakage(split, raw_digests=fake_digests)

    # Confirm target mutation in test split does NOT affect train-only scaler
    sid_to_idx = {sid: i for i, sid in enumerate(ds.sample_ids)}
    tr_idx = [sid_to_idx[s] for s in split.train_ids]
    te_idx = [sid_to_idx[s] for s in split.test_ids]

    scaler1 = ChannelScaler.fit(
        ds.channel_arrays, ds.channel_masks, tr_idx, split.train_ids, HYDRAULIC_CHANNEL_ORDER
    )
    # Perturb test data wildly — train scaler must stay bit-for-bit identical
    mutated = {k: v.copy() for k, v in ds.channel_arrays.items()}
    mutated["PS1"][te_idx] = 1e6
    scaler2 = ChannelScaler.fit(
        mutated, ds.channel_masks, tr_idx, split.train_ids, HYDRAULIC_CHANNEL_ORDER
    )
    assert scaler1.fit_hash() == scaler2.fit_hash()

    # Reject forbidden leakage channel name
    with pytest.raises(ValueError, match="Target leakage"):
        ChannelScaler.fit(
            {"stable_flag": ds.channel_arrays["PS1"]},
            {"stable_flag": ds.channel_masks["PS1"]},
            tr_idx,
            split.train_ids,
            ("stable_flag",),
        )

    # Extract features including an all-missing channel test
    arr_copy = {k: v.copy() for k, v in ds.channel_arrays.items()}
    msk_copy = {k: v.copy() for k, v in ds.channel_masks.items()}
    msk_copy["VS1"][tr_idx[0], :] = False
    feats, fnames = extract_statistical_features(arr_copy, msk_copy, HYDRAULIC_CHANNEL_ORDER, tr_idx)
    vs1_miss_col = fnames.index("VS1__missing_indicator")
    vs1_vf_col = fnames.index("VS1__valid_fraction")
    assert feats[0, vs1_miss_col] == 1.0
    assert feats[0, vs1_vf_col] == 0.0
    assert np.all(np.isfinite(feats))


def test_group_split_and_classical_baselines(tmp_path: Path) -> None:
    d_dir, manifest = build_hydraulic_fixture(tmp_path / "fix", n_cycles=120, seed=42, rate_scale=0.1)
    ds = parse_hydraulic_dataset(d_dir, manifest)
    gsplit = make_group_split(
        ds.manifest.source_id,
        ds.manifest.digest(),
        ds.sample_ids,
        ds.group_ids,
        seed=17,
    )
    assert_no_split_leakage(gsplit)

    sid_to_idx = {sid: i for i, sid in enumerate(ds.sample_ids)}
    tr_idx = [sid_to_idx[s] for s in gsplit.train_ids]
    va_idx = [sid_to_idx[s] for s in gsplit.validation_ids]
    te_idx = [sid_to_idx[s] for s in gsplit.test_ids]

    scaler = ChannelScaler.fit(
        ds.channel_arrays, ds.channel_masks, tr_idx, gsplit.train_ids, HYDRAULIC_CHANNEL_ORDER
    )
    sc_arr, sc_msk = scaler.transform_channels(ds.channel_arrays, ds.channel_masks)
    X_tr, fnames = extract_statistical_features(sc_arr, sc_msk, HYDRAULIC_CHANNEL_ORDER, tr_idx)
    X_va, _ = extract_statistical_features(sc_arr, sc_msk, HYDRAULIC_CHANNEL_ORDER, va_idx)
    X_te, _ = extract_statistical_features(sc_arr, sc_msk, HYDRAULIC_CHANNEL_ORDER, te_idx)

    prep = TabularPreprocessor.fit(X_tr, fnames, gsplit.train_ids)
    X_tr_s, X_va_s, X_te_s = prep.transform(X_tr), prep.transform(X_va), prep.transform(X_te)
    y_tr = {c: ds.targets.loc[gsplit.train_ids, c].tolist() for c in HYDRAULIC_COMPONENTS}
    y_va = {c: ds.targets.loc[gsplit.validation_ids, c].tolist() for c in HYDRAULIC_COMPONENTS}

    for name in ("majority", "logistic_regression", "random_forest", "gradient_boosting"):
        mdl = MultiComponentClassicalModel(name, HYDRAULIC_CLASS_MAP, seed=42)
        mdl.fit_select(X_tr_s, y_tr, X_va_s, y_va)
        probs = mdl.predict_proba(X_te_s)
        for comp in HYDRAULIC_COMPONENTS:
            assert probs[comp].shape == (len(te_idx), len(HYDRAULIC_CLASS_MAP[comp]))
            assert np.allclose(probs[comp].sum(axis=1), 1.0, atol=1e-6)
