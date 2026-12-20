"""Unit tests for Stage III (C21-C30): calibration, quality, fusion, selective, conformal, corruptions, attribution."""

from __future__ import annotations

import numpy as np
import torch

from machinasense.calibration.conformal import SplitConformalCalibrator
from machinasense.calibration.selective import SelectivePolicy, risk_coverage_curve
from machinasense.calibration.temperature import TemperatureCalibrator, multiclass_nll, softmax_np
from machinasense.data.hydraulic_spec import HYDRAULIC_CLASS_MAP
from machinasense.evaluation.attribution import (
    compute_sensor_occlusion,
    perturbation_rank_consistency,
)
from machinasense.features.quality import QualityMonitor
from machinasense.models.fusion import FusionDiagnosticModel
from machinasense.robustness.corruptions import CorruptionSpec, apply_corruption


def test_temperature_scaling_reduces_overconfident_nll() -> None:
    rng = np.random.default_rng(7)
    y = rng.integers(0, 3, size=200)
    logits = rng.normal(0.0, 1.0, size=(200, 3))
    logits[np.arange(200), y] += 1.2
    # Make logits artificially overconfident (scale by 5x)
    overconf = logits * 5.0
    cal = TemperatureCalibrator.fit({"c": overconf}, {"c": y})
    assert cal.temperatures["c"] > 1.5
    raw_nll = multiclass_nll(softmax_np(overconf), y)
    cal_nll = multiclass_nll(cal.transform_logits({"c": overconf})["c"], y)
    assert cal_nll < raw_nll


def test_quality_monitor_flags_missing_flatline_and_oor() -> None:
    rng = np.random.default_rng(1)
    chs = ("PS1", "TS1")
    raw = {"PS1": rng.normal(100.0, 5.0, (20, 40)), "TS1": rng.normal(40.0, 2.0, (20, 40))}
    msk = {"PS1": np.ones((20, 40), bool), "TS1": np.ones((20, 40), bool)}
    qm = QualityMonitor.fit_from_train(raw, msk, list(range(20)), chs)

    _, s_clean = qm.score_cycle({"PS1": raw["PS1"][0], "TS1": raw["TS1"][0]}, {"PS1": msk["PS1"][0], "TS1": msk["TS1"][0]})
    assert s_clean["all_missing"] is False

    # Flatline PS1 + all-missing TS1
    _, s_bad = qm.score_cycle(
        {"PS1": np.full(40, 500.0), "TS1": np.zeros(40)},
        {"PS1": np.ones(40, bool), "TS1": np.zeros(40, bool)},
    )
    assert "PS1:FLATLINE" in s_bad["flags"]
    assert "PS1:OUT_OF_RANGE" in s_bad["flags"]
    assert "TS1:ALL_MISSING" in s_bad["flags"]


def test_fusion_modes_and_all_missing_must_abstain() -> None:
    x = torch.randn(2, 5, 32)
    m = torch.ones(2, 5, 32, dtype=torch.bool)
    m[1, :, :] = False  # Sample 1 is all-missing
    q = torch.rand(2, 5, 6)
    for mode in ("concat", "equal_pool", "mask_only", "quality_gated"):
        mdl = FusionDiagnosticModel(5, {"c": ["a", "b", "c"]}, mode=mode, emb_dim=12)
        out = mdl.forward_with_diagnostics(x, m, q if mode == "quality_gated" else None)
        assert out["must_abstain"][0].item() is False  # type: ignore[index]
        assert out["must_abstain"][1].item() is True  # type: ignore[index]
        if mode == "quality_gated":
            gw = out["gate_weights"]
            assert torch.allclose(gw[1], torch.zeros_like(gw[1]))  # type: ignore[index]
            assert torch.allclose(gw[0].sum(), torch.tensor(1.0), atol=1e-5)  # type: ignore[index]


def test_selective_policy_conformal_and_corruptions() -> None:
    rng = np.random.default_rng(11)
    y = rng.integers(0, 3, size=100)
    probs = np.full((100, 3), 0.1)
    probs[np.arange(100), y] = 0.8
    # Flip 20 uncertain samples to errors with low confidence
    probs[:20] = [0.4, 0.35, 0.25]
    q_ok = [{"all_missing": False, "mean_valid_fraction": 1.0, "n_channels_total": 4, "n_channels_flagged": 0} for _ in range(100)]
    pol, info = SelectivePolicy.tune_on_calibration({"c": probs}, {"c": y}, q_ok, target_risk=0.05, min_coverage=0.5)
    assert info["cal_threshold"] >= 0.4

    is_corr = np.argmax(probs, axis=1) == y
    rc = risk_coverage_curve(np.max(probs, axis=1), is_corr)
    assert rc["aurc"] is not None and 0.0 <= rc["aurc"] <= rc["full_coverage_risk"] + 1e-6

    sc = SplitConformalCalibrator.fit({"c": probs}, {"c": y}, {"c": ["0", "1", "2"]}, alpha=0.1)
    ev = sc.evaluate({"c": probs}, {"c": y})
    assert ev["components"]["c"]["empirical_coverage"] >= 0.85

    arr = {"PS1": np.ones((4, 20), np.float32), "VS1": np.ones((4, 20), np.float32)}
    msk = {"PS1": np.ones((4, 20), bool), "VS1": np.ones((4, 20), bool)}
    for kind in ("missing_channel", "packet_drop", "additive_noise", "clipping", "bias_drift", "stuck_value", "burst_loss", "timestamp_jitter", "compound_multi", "all_missing"):
        ox, om, meta = apply_corruption(arr, msk, CorruptionSpec(kind, kind, 0.5, seed=7))
        assert meta["artificial_corruption"] is True
        if kind == "all_missing":
            assert not om["PS1"].any() and not om["VS1"].any()


def test_occlusion_attribution_non_causal_and_consistency() -> None:
    mdl = FusionDiagnosticModel(4, HYDRAULIC_CLASS_MAP, mode="mask_only", emb_dim=8)
    x = torch.randn(1, 4, 24)
    m = torch.ones(1, 4, 24, dtype=torch.bool)
    ev1 = compute_sensor_occlusion(mdl, x, m, ("A", "B", "C", "D"), HYDRAULIC_CLASS_MAP)
    ev2 = compute_sensor_occlusion(mdl, x + 0.01 * torch.randn_like(x), m, ("A", "B", "C", "D"), HYDRAULIC_CLASS_MAP)
    assert ev1["causal_claim"] is False
    rho = perturbation_rank_consistency(
        ev1["all_channel_drops"]["cooler_condition"],
        ev2["all_channel_drops"]["cooler_condition"],
    )
    assert -1.0 <= rho <= 1.0
