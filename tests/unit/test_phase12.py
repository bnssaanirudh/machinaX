"""Unit tests for Phase XII bearing adapters, neural architectures, adaptive reliability, and early warning."""

from __future__ import annotations

import numpy as np
import torch

from machinasense.data.bearing_benchmarks import (
    make_synthetic_run_to_failure_fixture,
    split_bearing_disjoint,
)
from machinasense.models.adaptive_reliability import AdaptiveSensorReliabilityFusion
from machinasense.models.phase12_models import CompactTransformer1D, InceptionTime1D, PatchMAE1D
from machinasense.prognostics.early_warning import ProspectiveEarlyWarningMonitor


def test_bearing_disjoint_split_and_fixture() -> None:
    samples = make_synthetic_run_to_failure_fixture("ims_fix", n_bearings=6, n_steps=20, seed=7)
    bids = [s.bearing_id for s in samples]
    sp = split_bearing_disjoint(bids, seed=7)
    assert set(sp["train"]).isdisjoint(sp["validation"])
    assert set(sp["train"]).isdisjoint(sp["test"])
    assert set(sp["validation"]).isdisjoint(sp["test"])
    assert len(sp["train"]) + len(sp["validation"]) + len(sp["test"]) == 6


def test_phase12_neural_shapes_and_all_missing_abstain() -> None:
    cmap = {"cooler": ["3", "20", "100"], "valve": ["73", "100"]}
    x = torch.randn(4, 17, 120)
    m = torch.ones(4, 17, 120, dtype=torch.bool)
    q = torch.ones(4, 17, 6)

    inc = InceptionTime1D(17, cmap)
    trf = CompactTransformer1D(17, cmap)
    mae = PatchMAE1D(17, patch_size=10, d_model=32)
    assert inc(x, m)["cooler"].shape == (4, 3)
    assert trf(x, m)["valve"].shape == (4, 2)
    assert torch.isfinite(mae.pretrain_loss(x)).item()

    adp = AdaptiveSensorReliabilityFusion(17, cmap)
    lg, info = adp(x, m, q)
    assert lg["cooler"].shape == (4, 3)
    assert not info["all_missing"].any()
    # All-missing input MUST force all_missing=True and max uncertainty = 1.0
    _, info_miss = adp(torch.zeros_like(x), torch.zeros_like(m), torch.zeros_like(q))
    assert info_miss["all_missing"].all()
    assert torch.allclose(info_miss["mean_entropy_uncertainty"], torch.ones(4))


def test_prospective_early_warning_causal_scoring() -> None:
    rng = np.random.default_rng(11)
    train_e = []
    test_e = []
    for i in range(6):
        t = np.linspace(0, 1, 80)
        sig = np.column_stack([t**2 + 0.05 * rng.standard_normal(80), t + 0.05 * rng.standard_normal(80)]).astype(np.float32)
        rul = np.arange(79, -1, -1, dtype=np.float32)
        if i < 4:
            train_e.append((sig, rul))
        else:
            test_e.append((f"e{i}", sig, rul))
    mon = ProspectiveEarlyWarningMonitor(warning_horizon_cycles=20, baseline_cycles=10, threshold=0.6).fit(train_e)
    ev = mon.evaluate_engines(test_e)
    assert ev["detection_rate"] == 1.0
    assert ev["lead_time_median_cycles"] is not None and ev["lead_time_median_cycles"] > 0
