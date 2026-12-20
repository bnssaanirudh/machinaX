"""Unit tests for C02 typed schemas, deterministic digests, and validation rejections."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from machinasense.schemas import (
    AcquisitionType,
    ChannelSpec,
    ConfigSpec,
    DatasetManifest,
    ModelBundle,
    PredictionRecord,
    RULRecord,
    SensorCycle,
    SplitManifest,
    export_json_schemas,
    load_config,
)


def test_config_spec_deterministic_digest(tmp_path: Path) -> None:
    c1 = ConfigSpec(config_id="cfg1", dataset_id="uci_hydraulic_447", task="multicomponent_diagnosis")
    c2 = ConfigSpec(config_id="cfg1", dataset_id="uci_hydraulic_447", task="multicomponent_diagnosis")
    assert c1.digest() == c2.digest()
    assert len(c1.digest()) == 64

    loaded = load_config(Path("configs/data/uci_hydraulic_447.yaml"))
    assert loaded.dataset_id == "uci_hydraulic_447"
    assert loaded.units["PS1"] == "bar"


def test_rejects_unknown_dataset_and_invalid_unit_and_schema_version() -> None:
    with pytest.raises(ValidationError, match="Unknown dataset_id"):
        ConfigSpec(config_id="bad", dataset_id="mystery_rig_999", task="multicomponent_diagnosis")
    with pytest.raises(ValidationError, match="Invalid unit"):
        ChannelSpec(name="PS1", unit="widgets", sampling_rate_hz=10.0, expected_length=100)
    with pytest.raises(ValidationError, match="Unsupported schema_version"):
        ConfigSpec(
            schema_version="9.9.9",
            config_id="badv",
            dataset_id="uci_hydraulic_447",
            task="multicomponent_diagnosis",
        )


def test_sensor_cycle_rejects_target_leakage_and_mismatched_masks() -> None:
    with pytest.raises(ValidationError, match="target leakage"):
        SensorCycle(
            sample_id="s1",
            dataset_id="fixture_hydraulic",
            group_id="g1",
            observed_until=60.0,
            channels={"PS1": [1.0, 2.0], "stable_flag": [0.0, 0.0]},
            sampling_rates={"PS1": 1.0, "stable_flag": 1.0},
            masks={"PS1": [True, True], "stable_flag": [True, True]},
            units={"PS1": "bar", "stable_flag": "dimensionless"},
        )
    with pytest.raises(ValidationError, match="Length mismatch"):
        SensorCycle(
            sample_id="s1",
            dataset_id="fixture_hydraulic",
            group_id="g1",
            observed_until=60.0,
            channels={"PS1": [1.0, 2.0]},
            sampling_rates={"PS1": 1.0},
            masks={"PS1": [True]},
            units={"PS1": "bar"},
        )


def test_split_manifest_rejects_overlap_group_leak_and_bad_hash() -> None:
    with pytest.raises(ValidationError, match="Split leakage"):
        SplitManifest(
            dataset_id="fixture_hydraulic",
            dataset_manifest_hash="a" * 64,
            group_policy="test",
            guard_gap=0,
            seed=42,
            train_ids=["s1", "s2"],
            validation_ids=["s2", "s3"],
            calibration_ids=["s4"],
            test_ids=["s5"],
        )
    with pytest.raises(ValidationError, match="Group leakage"):
        SplitManifest(
            dataset_id="fixture_hydraulic",
            dataset_manifest_hash="a" * 64,
            group_policy="test",
            guard_gap=0,
            seed=42,
            train_ids=["s1"],
            validation_ids=["s2"],
            calibration_ids=["s3"],
            test_ids=["s4"],
            group_assignments={"s1": "gA", "s2": "gA", "s3": "gC", "s4": "gD"},
        )
    sm = SplitManifest(
        dataset_id="fixture_hydraulic",
        dataset_manifest_hash="a" * 64,
        group_policy="test",
        guard_gap=0,
        seed=42,
        train_ids=["s1"],
        validation_ids=["s2"],
        calibration_ids=["s3"],
        test_ids=["s4"],
    ).with_computed_sha256()
    with pytest.raises(ValidationError, match="sha256 mismatch"):
        SplitManifest.model_validate({**sm.model_dump(), "sha256": "0" * 64})


def test_prediction_record_seal_and_tamper_detection() -> None:
    rec = PredictionRecord(
        sample_id="s1",
        work_unit_id="wu_001",
        dataset_id="fixture_hydraulic",
        group_id="blk_000",
        observed_until=60.0,
        model_id="cnn_v1",
        model_hash="abcd1234",
        input_manifest_hash="1234abcd",
        prediction_time="2026-12-20T00:00:00Z",
        component_probabilities={"cooler_condition": {"3": 0.1, "20": 0.2, "100": 0.7}},
        predicted_labels={"cooler_condition": "100"},
        latency_ms=1.2,
    ).sealed()
    assert len(rec.record_digest) == 64
    with pytest.raises(ValidationError, match="digest mismatch"):
        PredictionRecord.model_validate({**rec.model_dump(), "latency_ms": 99.9})
    with pytest.raises(ValidationError, match="reason_code"):
        PredictionRecord(
            sample_id="s1",
            work_unit_id="wu_001",
            dataset_id="fixture_hydraulic",
            group_id="blk_000",
            observed_until=60.0,
            model_id="cnn_v1",
            model_hash="abcd1234",
            input_manifest_hash="1234abcd",
            prediction_time="2026-12-20T00:00:00Z",
            component_probabilities={"cooler_condition": {"3": 0.1, "20": 0.2, "100": 0.7}},
            predicted_labels={"cooler_condition": "UNKNOWN"},
            abstain=True,
            reason_codes=[],
            latency_ms=1.2,
        )


def test_rul_record_blocks_non_longitudinal_datasets() -> None:
    with pytest.raises(ValidationError, match="lacks longitudinal"):
        RULRecord(
            dataset_id="uci_hydraulic_447",
            unit_id="u1",
            cycle=10,
            observed_until=600.0,
            point_estimate=50.0,
            model_id="rul_v1",
        )
    ok = RULRecord(
        dataset_id="nasa_cmapss",
        unit_id="eng_001",
        cycle=10,
        observed_until=10.0,
        point_estimate=50.0,
        interval_low=35.0,
        interval_high=65.0,
        coverage_target=0.9,
        model_id="rul_v1",
    )
    assert ok.interval_low == 35.0


def test_model_bundle_and_export_json_schemas(tmp_path: Path) -> None:
    bundle = ModelBundle(
        model_id="m1",
        model_version="1.0.0",
        task="multicomponent_diagnosis",
        dataset_id="fixture_hydraulic",
        acquisition_type=AcquisitionType.SYNTHETIC_FIXTURE,
        architecture="cnn1d",
        config_digest="a" * 64,
        split_hash="b" * 64,
        files_sha256={"weights.pt": "c" * 64},
        created_at="2026-12-20T00:00:00Z",
    ).sealed()
    assert bundle.bundle_digest == bundle.compute_digest()
    written = export_json_schemas(tmp_path / "schemas")
    assert len(written) == 7
    dm = DatasetManifest(
        source_id="fixture_hydraulic",
        version="v1",
        license="internal",
        source_url="local://x",
        acquisition_type=AcquisitionType.SYNTHETIC_FIXTURE,
        downloaded_at="2026-12-20T00:00:00Z",
        file_hashes={"profile.txt": "d" * 64},
        schema={"PS1": ChannelSpec(name="PS1", unit="bar", sampling_rate_hz=10.0, expected_length=60)},
        n_samples=10,
    )
    assert len(dm.digest()) == 64
