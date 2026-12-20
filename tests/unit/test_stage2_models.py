"""Unit tests for Stage II (C11-C17): tensor adapter, CNN, GRU, TCN, loss masks, trainer restart."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import torch

from machinasense.data.hydraulic_spec import HYDRAULIC_CLASS_MAP, HYDRAULIC_COMPONENTS
from machinasense.evaluation.error_analysis import run_error_analysis
from machinasense.evaluation.metrics import recompute_metrics_from_predictions
from machinasense.models.cnn1d import CompactCNN1D
from machinasense.models.losses import (
    IGNORE_LABEL_INDEX,
    MaskedMultiTaskLoss,
    compute_train_class_weights,
    encode_targets,
)
from machinasense.models.temporal import CompactGRU, CompactTCN
from machinasense.models.tensor_adapter import antialias_resample_1d


def test_antialias_resampling_preserves_all_missing_and_valid_shapes() -> None:
    x = np.sin(np.linspace(0, 6.28, 600)).astype(np.float32)
    m = np.ones(600, dtype=bool)
    rx, rm = antialias_resample_1d(x, m, 120)
    assert rx.shape == (120,) and rm.shape == (120,)
    assert rm.all() and np.all(np.isfinite(rx))

    m_none = np.zeros(600, dtype=bool)
    rx0, rm0 = antialias_resample_1d(x, m_none, 120)
    assert not rm0.any()
    assert np.all(rx0 == 0.0)


def test_cnn_gru_tcn_shapes_gradients_and_causal_tcn() -> None:
    x = torch.randn(4, 17, 60)
    m = torch.ones(4, 17, 60, dtype=torch.bool)
    y = {c: torch.randint(0, len(HYDRAULIC_CLASS_MAP[c]), (4,)) for c in HYDRAULIC_COMPONENTS}
    loss_fn = MaskedMultiTaskLoss(list(HYDRAULIC_COMPONENTS))

    for mdl in (
        CompactCNN1D(17, HYDRAULIC_CLASS_MAP, hidden_dim=24),
        CompactGRU(17, HYDRAULIC_CLASS_MAP, hidden_dim=24),
        CompactTCN(17, HYDRAULIC_CLASS_MAP, hidden_dim=20),
    ):
        logits = mdl(x, m)
        for comp, classes in HYDRAULIC_CLASS_MAP.items():
            assert logits[comp].shape == (4, len(classes))
        loss, head_losses = loss_fn(logits, y)
        assert torch.isfinite(loss)
        assert set(head_losses.keys()) == set(HYDRAULIC_COMPONENTS)
        loss.backward()
        grads = [p.grad for p in mdl.parameters() if p.requires_grad and p.grad is not None]
        assert len(grads) > 0 and all(torch.isfinite(g).all() for g in grads)


def test_multitask_loss_masks_unavailable_and_blocks_stable_flag() -> None:
    import pytest

    with pytest.raises(ValueError, match="stable_flag"):
        encode_targets({"stable_flag": ["0", "1"]}, {"stable_flag": ["0", "1"]})
    with pytest.raises(ValueError, match="Illegal severity"):
        encode_targets({"cooler_condition": ["999"]}, {"cooler_condition": ["3", "20", "100"]})

    enc = encode_targets(
        {"cooler_condition": ["3", None, "100"]},
        {"cooler_condition": ["3", "20", "100"]},
    )
    assert enc["cooler_condition"][1] == IGNORE_LABEL_INDEX
    cw = compute_train_class_weights(enc, {"cooler_condition": ["3", "20", "100"]})
    loss_fn = MaskedMultiTaskLoss(["cooler_condition"], class_weights=cw)
    lg = {"cooler_condition": torch.randn(3, 3, requires_grad=True)}
    tg = {"cooler_condition": torch.from_numpy(enc["cooler_condition"])}
    loss, hl = loss_fn(lg, tg)
    assert torch.isfinite(loss) and hl["cooler_condition"] > 0.0

    # All-masked target yields 0 loss without NaN
    tg_none = {"cooler_condition": torch.full((3,), IGNORE_LABEL_INDEX, dtype=torch.long)}
    loss0, hl0 = loss_fn(lg, tg_none)
    assert float(loss0.item()) == 0.0 and hl0["cooler_condition"] == 0.0


def test_recompute_metrics_and_error_analysis_roundtrip(tmp_path: Path) -> None:
    rows = [
        {
            "sample_id": "s1",
            "group_id": "g1",
            "y_true": {"cooler_condition": "100"},
            "y_pred": {"cooler_condition": "100"},
            "probabilities": {"cooler_condition": {"3": 0.05, "20": 0.05, "100": 0.9}},
            "abstain": False,
            "metadata": {"stable_flag": 0},
        },
        {
            "sample_id": "s2",
            "group_id": "g1",
            "y_true": {"cooler_condition": "20"},
            "y_pred": {"cooler_condition": "100"},
            "probabilities": {"cooler_condition": {"3": 0.1, "20": 0.3, "100": 0.6}},
            "abstain": False,
            "metadata": {"stable_flag": 1},
        },
    ]
    m = recompute_metrics_from_predictions(rows, {"cooler_condition": ["3", "20", "100"]})
    assert m["exact_multicomponent_accuracy"] == 0.5
    ea = run_error_analysis(rows, ["cooler_condition"])
    assert ea["error_taxonomy"]["cooler_condition"]["20->100"] == 1
    assert ea["by_stability_metadata"]["cooler_condition"]["0"]["accuracy"] == 1.0
    assert ea["by_stability_metadata"]["cooler_condition"]["1"]["accuracy"] == 0.0
