"""Tests for Stage IV (AI4I, C-MAPSS), Stage V (SQLite, registry, alerts, replay), Stage VII & VIII."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import torch

from machinasense.data.ai4i import build_ai4i_fixture, prepare_ai4i_features, run_ai4i_baselines
from machinasense.data.cmapss import (
    build_cmapss_fixture,
    phm08_asymmetric_score,
    run_cmapss_pipeline,
)
from machinasense.hashing import sha256_file
from machinasense.models.advanced import (
    CausalEMAState,
    ContextReliabilityHead,
    MaskAwareSensorGraphModel,
    MaskedSignalAutoencoderSSL,
    MultirateStemEncoder,
    build_subsystem_adjacency,
)
from machinasense.replay.gateway import AssetStreamBuffer, ReadOnlyReplayGateway, TelemetryEvent
from machinasense.robustness.drift import FeatureShiftDetector
from machinasense.robustness.state_machine import (
    AdvisorySignals,
    AdvisoryState,
    DriftAdvisoryStateMachine,
)
from machinasense.schemas import AcquisitionType, ModelBundle, PredictionRecord
from machinasense.serving.alerts import AlertPolicy
from machinasense.storage.model_registry import CorruptBundleError, LocalModelRegistry
from machinasense.storage.sqlite_audit import SQLiteAuditStore


def test_ai4i_leakage_guard_and_baselines(tmp_path: Path) -> None:
    csv_path = build_ai4i_fixture(tmp_path / "ai4i", n_rows=260, seed=42)
    df = pd.read_csv(csv_path)
    for bad_col in ("UDI", "Product ID", "Machine failure", "TWF", "HDF", "PWF", "OSF", "RNF"):
        with pytest.raises(ValueError, match="leakage"):
            prepare_ai4i_features(df, ["Air temperature [K]", bad_col])
    res = run_ai4i_baselines(csv_path, seed=42, acquisition_type="synthetic_fixture")
    assert res["acquisition_type"] == "synthetic_fixture"
    assert set(res["models"].keys()) == {
        "calibrated_logistic",
        "random_forest",
        "gradient_boosting",
        "small_mlp",
        "balanced_pytorch_mlp",
    }


def test_cmapss_phm08_formula_and_engine_pipeline(tmp_path: Path) -> None:
    # Early error (-13) -> exp(1)-1 ≈ 1.7183; Late error (+10) -> exp(1)-1 ≈ 1.7183
    s_early = phm08_asymmetric_score(np.array([100.0]), np.array([87.0]))
    s_late = phm08_asymmetric_score(np.array([100.0]), np.array([110.0]))
    assert abs(s_early - (np.e - 1.0)) < 1e-6
    assert abs(s_late - (np.e - 1.0)) < 1e-6
    # Late error penalized more than equal-magnitude early error
    assert phm08_asymmetric_score(np.array([50.0]), np.array([65.0])) > phm08_asymmetric_score(
        np.array([50.0]), np.array([35.0])
    )

    # Blocked when files absent
    blk = run_cmapss_pipeline(tmp_path / "missing_cmapss")
    assert blk["status"] == "BLOCKED"

    fdir = build_cmapss_fixture(tmp_path / "cmapss", n_engines=16, seed=42)
    res = run_cmapss_pipeline(fdir, seed=42, window=10)
    assert res["acquisition_type"] == "synthetic_fixture"
    assert res["models"]["ridge"]["uncapped_eval"] is True
    assert len(res["sample_replay_records"]) > 0


def test_sqlite_atomic_idempotency_crash_rollback_hash_chain_and_feedback(tmp_path: Path) -> None:
    db = SQLiteAuditStore(tmp_path / "audit.db")
    assert db.current_schema_version() == 3

    rec = PredictionRecord(
        sample_id="s1",
        work_unit_id="wu1",
        dataset_id="fixture_hydraulic",
        group_id="g1",
        observed_until=60.0,
        model_id="m1",
        model_hash="abcd1234",
        input_manifest_hash="1234abcd",
        prediction_time="2026-12-20T00:00:00Z",
        component_probabilities={"cooler_condition": {"3": 0.1, "20": 0.2, "100": 0.7}},
        predicted_labels={"cooler_condition": "100"},
        latency_ms=1.0,
    ).sealed()

    # Simulated crash before commit MUST roll back cleanly (0 rows persisted)
    with pytest.raises(RuntimeError, match="Simulated crash"):
        db.record_prediction_atomic(rec, event_key="ev1", fail_after_insert_for_test=True)
    assert db.count_predictions() == 0

    inserted1, _ = db.record_prediction_atomic(rec, event_key="ev1")
    inserted2, _ = db.record_prediction_atomic(rec, event_key="ev1")  # idempotent duplicate
    assert inserted1 is True and inserted2 is False
    assert db.count_predictions() == 1 and db.count_outbox_pending() == 1
    assert db.verify_integrity_chain()[0] is True

    # Feedback separated from predictions, detects duplicates and contradictions
    f1 = db.record_feedback(
        feedback_key="fb1", event_key="ev1", model_id="m1", model_version="1.0",
        disposition="confirmed", operator_role="operator",
    )
    f_dup = db.record_feedback(
        feedback_key="fb1", event_key="ev1", model_id="m1", model_version="1.0",
        disposition="confirmed", operator_role="operator",
    )
    f_contra = db.record_feedback(
        feedback_key="fb2", event_key="ev1", model_id="m1", model_version="1.0",
        disposition="rejected", operator_role="operator",
    )
    assert f1["inserted"] and f_dup["duplicate"] and f_contra["contradiction"]
    # Frozen prediction intact
    assert db.verify_integrity_chain()[0] is True

    # Tamper detection catches DB corruption
    db.conn.execute("UPDATE predictions SET model_hash='TAMPERED' WHERE event_key='ev1'")
    assert db.verify_integrity_chain()[0] is False
    db.close()

    # Concurrent worker-thread write test (matches FastAPI AnyIO threadpool!)
    from concurrent.futures import ThreadPoolExecutor

    db_mt = SQLiteAuditStore(tmp_path / "audit_mt.db")

    def _insert(i: int) -> bool:
        r_i = PredictionRecord(
            sample_id=f"mt_{i}",
            work_unit_id="wu_mt",
            dataset_id="fixture_hydraulic",
            group_id="g_mt",
            observed_until=float((i + 1) * 60),
            model_id="m1",
            model_hash="abcd1234",
            input_manifest_hash="1234abcd",
            prediction_time="2026-12-20T00:00:00Z",
            component_probabilities={"cooler_condition": {"3": 0.1, "20": 0.2, "100": 0.7}},
            predicted_labels={"cooler_condition": "100"},
            latency_ms=1.0,
        ).sealed()
        ins, _ = db_mt.record_prediction_atomic(r_i, event_key=f"mt_{i}")
        return ins

    with ThreadPoolExecutor(max_workers=6) as ex:
        results_mt = list(ex.map(_insert, range(30)))
    assert all(results_mt)
    assert db_mt.count_predictions() == 30
    assert db_mt.verify_integrity_chain()[0] is True
    db_mt.close()


def test_model_registry_immutability_rollback_and_corrupt_rejection(tmp_path: Path) -> None:
    reg = LocalModelRegistry(tmp_path / "reg")
    w1 = tmp_path / "w1.bin"
    w2 = tmp_path / "w2.bin"
    w1.write_bytes(b"weights_v1")
    w2.write_bytes(b"weights_v2")

    b1 = ModelBundle(
        model_id="cnn", model_version="1.0", task="multicomponent_diagnosis",
        dataset_id="fixture_hydraulic", acquisition_type=AcquisitionType.SYNTHETIC_FIXTURE,
        architecture="cnn1d", config_digest="a" * 64, split_hash="b" * 64,
        files_sha256={"w.bin": sha256_file(w1)}, created_at="2026-12-20T00:00:00Z",
    ).sealed()
    b2 = b1.model_copy(
        update={"model_version": "2.0", "files_sha256": {"w.bin": sha256_file(w2)}, "bundle_digest": ""}
    ).sealed()

    reg.register(b1, {"w.bin": w1})
    reg.register(b2, {"w.bin": w2})
    reg.promote("cnn", "1.0")
    reg.promote("cnn", "2.0")
    assert reg.active_bundle().model_version == "2.0"  # type: ignore[union-attr]
    reg.rollback()
    assert reg.active_bundle().model_version == "1.0"  # type: ignore[union-attr]

    # Corrupt file on disk MUST be rejected
    (reg.bundle_dir("cnn", "1.0") / "w.bin").write_bytes(b"CORRUPTED")
    with pytest.raises(CorruptBundleError, match="checksum mismatch"):
        reg.active_bundle()


def test_replay_gateway_alerts_drift_fsm_and_advanced_models() -> None:
    buf = AssetStreamBuffer("rig1", max_size=3, expected_units={"PS1": "bar"})
    assert buf.ingest(TelemetryEvent("rig1", "PS1", 1, 1.0, 1.1, 100.0, "bar")) == "ACCEPTED"
    assert buf.ingest(TelemetryEvent("rig1", "PS1", 1, 1.0, 1.2, 100.0, "bar")) == "DUPLICATE"
    assert buf.ingest(TelemetryEvent("rig1", "PS1", 2, 0.5, 1.3, 100.0, "bar")) == "ACCEPTED_LATE"
    with pytest.raises(ValueError, match="Future event"):
        buf.ingest(TelemetryEvent("rig1", "PS1", 3, 10.0, 10.0, 100.0, "bar"), watermark_time_s=5.0)
    with pytest.raises(ValueError, match="Unit conflict"):
        buf.ingest(TelemetryEvent("rig1", "PS1", 4, 2.0, 2.1, 100.0, "C"))

    gw = ReadOnlyReplayGateway(expected_units={"PS1": "bar"})
    rep = gw.replay_events([
        TelemetryEvent("rig1", "PS1", 1, 2.0, 2.0, 101.0, "bar"),
        TelemetryEvent("rig1", "PS1", 0, 1.0, 1.0, 100.0, "bar"),
    ])
    assert rep["actuation_commands_issued"] == 0
    assert rep["outcomes"][0]["sequence"] == 0

    # Alert hysteresis suppresses single-cycle blip
    pol = AlertPolicy(enter_persistence=3, exit_persistence=2, debounce_cycles=1)
    seq = [
        {"sample_id": "0", "y_pred": {"cooler_condition": "20", "valve_condition": "100", "pump_leakage": "0", "hydraulic_accumulator": "130"}, "y_true": {"cooler_condition": "100", "valve_condition": "100", "pump_leakage": "0", "hydraulic_accumulator": "130"}},
        {"sample_id": "1", "y_pred": {"cooler_condition": "100", "valve_condition": "100", "pump_leakage": "0", "hydraulic_accumulator": "130"}, "y_true": {"cooler_condition": "100", "valve_condition": "100", "pump_leakage": "0", "hydraulic_accumulator": "130"}},
    ]
    assert pol.evaluate_sequence(seq)["total_alerts_raised"] == 0

    # Drift detector & FSM reachability
    rng = np.random.default_rng(5)
    det = FeatureShiftDetector.fit(rng.normal(0, 1, (100, 6)), rng.normal(0, 1, (40, 6)))
    stream = [rng.normal(0, 1, (20, 6)) for _ in range(3)] + [rng.normal(4, 1, (20, 6)) for _ in range(3)]
    ev = det.evaluate_delay_and_power(stream, shift_start_idx=3)
    assert ev["detection_power"] == 1.0 and ev["detection_delay_windows"] == 0

    fsm = DriftAdvisoryStateMachine(recovery_cycles_required=2, degraded_cycles_required=2)
    assert fsm.step(AdvisorySignals(True, False, True, False)) == AdvisoryState.WATCH
    assert fsm.step(AdvisorySignals(True, False, True, False)) == AdvisoryState.DEGRADED
    assert fsm.step(AdvisorySignals(False, True, False, True)) == AdvisoryState.UNKNOWN
    assert fsm.step(AdvisorySignals(True, False, False, False)) == AdvisoryState.RECOVERY
    assert fsm.step(AdvisorySignals(True, False, False, False)) == AdvisoryState.NORMAL

    # Stage VII models: multirate stems, SSL, permutation-equivariant sensor graph, context head, causal EMA
    mr = MultirateStemEncoder({"100Hz": ["PS1"], "10Hz": ["FS1"], "1Hz": ["TS1"]}, {"c": ["a", "b"]})
    out_mr = mr(
        {"PS1": torch.randn(2, 60), "FS1": torch.randn(2, 20), "TS1": torch.randn(2, 6)},
        {"PS1": torch.ones(2, 60, dtype=torch.bool), "FS1": torch.ones(2, 20, dtype=torch.bool), "TS1": torch.ones(2, 6, dtype=torch.bool)},
    )
    assert out_mr["c"].shape == (2, 2)

    ssl = MaskedSignalAutoencoderSSL(4, hidden_dim=16)
    loss_ssl = ssl.pretrain_loss(torch.randn(3, 4, 24), torch.ones(3, 4, 24, dtype=torch.bool))
    assert torch.isfinite(loss_ssl)

    adj = build_subsystem_adjacency(("PS1", "PS2", "TS1"), {"PS1": "p", "PS2": "p", "TS1": "t"})
    gnn = MaskAwareSensorGraphModel(adj, {"c": ["a", "b"]}, emb_dim=8)
    gnn.eval()
    xg = torch.randn(2, 3, 16)
    mg = torch.ones(2, 3, 16, dtype=torch.bool)
    perm = [2, 0, 1]
    h1, g1 = gnn.message_pass(xg, mg)
    h2, g2 = gnn.message_pass(xg[:, perm, :], mg[:, perm, :], adj[perm][:, perm])
    assert torch.allclose(g1, g2, atol=1e-5)  # exact graph permutation invariance!
    assert torch.allclose(h1[:, perm, :], h2, atol=1e-5)  # exact node permutation equivariance!

    rel = ContextReliabilityHead(quality_dim=6, context_dim=3)
    assert rel(torch.rand(2, 4, 6), torch.rand(2, 3)).shape == (2, 4)

    ema = CausalEMAState(alpha=0.5)
    p1 = ema.update("runA", {"c": torch.tensor([1.0, 0.0])})
    p2 = ema.update("runA", {"c": torch.tensor([0.0, 1.0])})
    assert torch.allclose(p2["c"], torch.tensor([0.5, 0.5]))
    ema.reset("runA")
    p3 = ema.update("runA", {"c": torch.tensor([0.0, 1.0])})
    assert torch.allclose(p3["c"], torch.tensor([0.0, 1.0]))
    assert torch.allclose(p1["c"], torch.tensor([1.0, 0.0]))
