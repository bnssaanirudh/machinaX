"""Integration & security tests for MQTT read-only contract, SQLite backup/restore, tamper detection (C55, C82, C88, C89, C94)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from machinasense.evaluation.independent_audit import verify_stage1_directory
from machinasense.hashing import sha256_file
from machinasense.replay.mqtt_adapter import (
    MQTTAdapterConfig,
    MQTTContractError,
    ReadOnlyMQTTAdapter,
)
from machinasense.schemas import AcquisitionType, ModelBundle, PredictionRecord
from machinasense.storage.model_registry import CorruptBundleError, LocalModelRegistry
from machinasense.storage.sqlite_audit import SQLiteAuditStore


def test_mqtt_read_only_security_contracts() -> None:
    # Non-loopback without TLS/auth MUST be rejected
    with pytest.raises(MQTTContractError, match="use_tls"):
        ReadOnlyMQTTAdapter(MQTTAdapterConfig(broker_host="10.0.0.5", use_tls=False))
    with pytest.raises(MQTTContractError, match="Authentication"):
        ReadOnlyMQTTAdapter(MQTTAdapterConfig(broker_host="10.0.0.5", use_tls=True))
    # Wildcard prefix MUST be rejected
    with pytest.raises(MQTTContractError, match="Wildcard"):
        ReadOnlyMQTTAdapter(
            MQTTAdapterConfig(broker_host="127.0.0.1", local_loopback_test=True, allowed_topic_prefixes=("machina/#",))
        )
    # Loopback flag on non-loopback host MUST be rejected
    with pytest.raises(MQTTContractError, match="loopback"):
        ReadOnlyMQTTAdapter(MQTTAdapterConfig(broker_host="evil.example.com", local_loopback_test=True))

    adapter = ReadOnlyMQTTAdapter(
        MQTTAdapterConfig(broker_host="127.0.0.1", local_loopback_test=True),
        expected_units={"PS1": "bar"},
    )
    # Write/command method strictly blocked
    with pytest.raises(PermissionError, match="forbids publish"):
        adapter.publish("machinasense/readonly/rig1", b"{}")

    # Unexpected topic rejected
    with pytest.raises(MQTTContractError, match="UNEXPECTED_TOPIC"):
        adapter.handle_message("factory/cmd/valve_close", b"{}", ingest_time_s=1.0)

    # NaN JSON rejected
    bad_nan = b'{"asset_id":"r1","channel":"PS1","sequence":1,"device_time_s":1.0,"unit":"bar","value":NaN}'
    with pytest.raises(MQTTContractError, match="INVALID_JSON"):
        adapter.handle_message("machinasense/readonly/r1", bad_nan, ingest_time_s=1.0)

    # Bool / non-numeric device_time_s and sequence MUST raise MQTTContractError (not ValueError/coercion)
    bad_dt_bool = b'{"asset_id":"r1","channel":"PS1","sequence":2,"device_time_s":true,"unit":"bar","value":1.0}'
    with pytest.raises(MQTTContractError, match="INVALID_DEVICE_TIME"):
        adapter.handle_message("machinasense/readonly/r1", bad_dt_bool, ingest_time_s=1.3)
    bad_dt_str = b'{"asset_id":"r1","channel":"PS1","sequence":2,"device_time_s":"bad","unit":"bar","value":1.0}'
    with pytest.raises(MQTTContractError, match="INVALID_DEVICE_TIME"):
        adapter.handle_message("machinasense/readonly/r1", bad_dt_str, ingest_time_s=1.3)
    bad_seq_bool = b'{"asset_id":"r1","channel":"PS1","sequence":true,"device_time_s":2.0,"unit":"bar","value":1.0}'
    with pytest.raises(MQTTContractError, match="INVALID_SEQUENCE"):
        adapter.handle_message("machinasense/readonly/r1", bad_seq_bool, ingest_time_s=1.3)
    bad_seq_float = b'{"asset_id":"r1","channel":"PS1","sequence":2.5,"device_time_s":2.0,"unit":"bar","value":1.0}'
    with pytest.raises(MQTTContractError, match="INVALID_SEQUENCE"):
        adapter.handle_message("machinasense/readonly/r1", bad_seq_float, ingest_time_s=1.3)

    # Valid telemetry accepted & duplicate handled idempotently
    good = json.dumps(
        {
            "asset_id": "r1",
            "channel": "PS1",
            "sequence": 1,
            "device_time_s": 1.0,
            "unit": "bar",
            "value": 160.2,
            "synthetic_or_recorded": "simulated_mqtt",
        }
    ).encode("utf-8")
    assert adapter.handle_message("machinasense/readonly/r1", good, ingest_time_s=1.1) == "ACCEPTED"
    assert adapter.handle_message("machinasense/readonly/r1", good, ingest_time_s=1.2) == "DUPLICATE"
    assert adapter.accepted_count == 2 and adapter.rejected_count == 6


def test_sqlite_online_backup_restore_and_corrupt_rollback(tmp_path: Path) -> None:
    src_db = tmp_path / "src.db"
    bak_db = tmp_path / "backup.db"
    store = SQLiteAuditStore(src_db)
    for i in range(5):
        rec = PredictionRecord(
            sample_id=f"bk_{i}",
            work_unit_id="wu_bk",
            dataset_id="fixture_hydraulic",
            group_id="g0",
            observed_until=float((i + 1) * 60),
            model_id="m1",
            model_hash="abcd1234",
            input_manifest_hash="1234abcd",
            prediction_time="2026-12-20T00:00:00Z",
            component_probabilities={"cooler_condition": {"3": 0.1, "20": 0.1, "100": 0.8}},
            predicted_labels={"cooler_condition": "100"},
            latency_ms=1.0,
        ).sealed()
        store.record_prediction_atomic(rec, event_key=f"bk_{i}")

    # Online WAL-safe backup()
    dst_conn = sqlite3.connect(str(bak_db))
    store.conn.backup(dst_conn)
    dst_conn.close()
    store.close()

    restored = SQLiteAuditStore(bak_db)
    assert restored.count_predictions() == 5
    assert restored.verify_integrity_chain()[0] is True
    # Corrupt restored snapshot -> integrity check MUST fail
    restored.conn.execute("UPDATE predictions SET prev_chain_hash='BAD' WHERE event_key='bk_3'")
    assert restored.verify_integrity_chain()[0] is False
    restored.close()

    # Corrupt newly promoted model bundle -> registry rejects & rollback recovers healthy v1
    reg = LocalModelRegistry(tmp_path / "reg")
    w1, w2 = tmp_path / "w1.bin", tmp_path / "w2.bin"
    w1.write_bytes(b"good_v1")
    w2.write_bytes(b"bad_after_promote_v2")
    b1 = ModelBundle(
        model_id="cnn", model_version="1.0", task="multicomponent_diagnosis",
        dataset_id="fixture_hydraulic", acquisition_type=AcquisitionType.SYNTHETIC_FIXTURE,
        architecture="cnn1d", config_digest="a" * 64, split_hash="b" * 64,
        files_sha256={"w.bin": sha256_file(w1)}, created_at="2026-12-20T00:00:00Z",
    ).sealed()
    b2 = b1.model_copy(update={"model_version": "2.0", "files_sha256": {"w.bin": sha256_file(w2)}, "bundle_digest": ""}).sealed()
    reg.register(b1, {"w.bin": w1})
    reg.register(b2, {"w.bin": w2})
    reg.promote("cnn", "1.0")
    reg.promote("cnn", "2.0")
    (reg.bundle_dir("cnn", "2.0") / "w.bin").write_bytes(b"DISK_CORRUPTION")
    with pytest.raises(CorruptBundleError):
        reg.active_bundle()
    reg.rollback()
    assert reg.active_bundle().model_version == "1.0"  # type: ignore[union-attr]


def test_independent_verifier_catches_tampered_prediction_jsonl(tmp_path: Path) -> None:
    from machinasense.data.hydraulic_download import build_hydraulic_fixture
    from machinasense.data.stage1_runner import run_stage1_pipeline

    fix_dir, _ = build_hydraulic_fixture(tmp_path / "fix", n_cycles=60, seed=7, rate_scale=0.1)
    run_dir = tmp_path / "run"
    run_stage1_pipeline(fix_dir, run_dir, block_size=10, guard_gap=1, seed=7)

    ok_rep = verify_stage1_directory(run_dir)
    assert ok_rep["ok"] is True

    # Tamper a single prediction JSONL line
    jp = next((run_dir / "predictions").glob("*_test_*.jsonl"))
    rows = [json.loads(line) for line in jp.read_text(encoding="utf-8").splitlines() if line.strip()]
    rows[0]["y_pred"]["cooler_condition"] = "3" if rows[0]["y_pred"]["cooler_condition"] != "3" else "100"
    jp.write_text("\n".join(json.dumps(r, sort_keys=True) for r in rows) + "\n", encoding="utf-8")

    bad_rep = verify_stage1_directory(run_dir)
    assert bad_rep["ok"] is False
    assert len(bad_rep["hash_mismatches"]) >= 1
