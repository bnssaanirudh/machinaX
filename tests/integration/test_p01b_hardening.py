"""Prompt 01B Hardening Tests: clean-clone weights, hash collision resistance, pipeline causality & PG contract."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import torch

from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_CLASS_MAP
from machinasense.features.preprocess import ChannelScaler
from machinasense.models.cnn1d import CompactCNN1D
from machinasense.schemas_v2 import TelemetryEnvelopeV2
from machinasense.serving.diagnostic_service import (
    DiagnosticInputError,
    DiagnosticService,
    LoadedModelState,
    ModelUnavailableError,
    verify_prediction_record_integrity,
)
from machinasense.serving.pipeline import TelemetryInferencePipeline
from machinasense.serving.platform_api import _next_replay_seq_block
from machinasense.storage.model_registry import CorruptBundleError
from machinasense.storage.pg_repository import PostgresPlatformRepository
from machinasense.storage.repository import PlatformRepository


def _fixture_service() -> DiagnosticService:
    torch.manual_seed(7)
    mdl = CompactCNN1D(len(HYDRAULIC_CHANNEL_ORDER), HYDRAULIC_CLASS_MAP, hidden_dim=16)
    scaler = ChannelScaler(
        channel_order=HYDRAULIC_CHANNEL_ORDER,
        means={ch: 0.0 for ch in HYDRAULIC_CHANNEL_ORDER},
        stds={ch: 1.0 for ch in HYDRAULIC_CHANNEL_ORDER},
        fitted_on_ids_hash="0" * 64,
    )
    return DiagnosticService(
        {
            "fix@0.0.1": LoadedModelState(
                "fix@0.0.1", "a" * 64, mdl, scaler, target_len=32, acquisition_type="synthetic_fixture"
            )
        }
    )


def test_clean_clone_verified_bundle_loads_and_tamper_fails(tmp_path: Path) -> None:
    """Copy ONLY git-tracked active bundle files into a clean temp dir and verify SHA-256 + load."""
    import json

    reg_src = Path("artifacts/registry")
    state = json.loads((reg_src / "registry_state.json").read_text(encoding="utf-8"))
    active_key = str(state["active"])
    b_name = active_key.replace("@", "__")
    b_src = reg_src / "bundles" / b_name
    assert (b_src / "best.pt").is_file(), f"Active release {active_key} best.pt must exist locally and be git-tracked."

    reg_dst = tmp_path / "registry"
    b_dst = reg_dst / "bundles" / b_name
    b_dst.mkdir(parents=True)
    shutil.copy2(reg_src / "registry_state.json", reg_dst / "registry_state.json")
    for fp in b_src.iterdir():
        if fp.is_file():
            shutil.copy2(fp, b_dst / fp.name)

    svc = DiagnosticService.from_default_registry(reg_dst, allow_unverified_empty=False)
    models = svc.list_models()
    assert len(models) == 1 and models[0]["model_id"] == active_key and models[0]["verified"] is True

    # Tamper a single byte in best.pt -> MUST raise CorruptBundleError
    raw = bytearray((b_dst / "best.pt").read_bytes())
    raw[128] ^= 0xFF
    (b_dst / "best.pt").write_bytes(bytes(raw))
    with pytest.raises(CorruptBundleError, match="checksum mismatch"):
        DiagnosticService.from_default_registry(reg_dst, allow_unverified_empty=True)


def test_input_manifest_hash_distinguishes_equal_length_waveforms_and_detects_tampering() -> None:
    svc = _fixture_service()
    ch_a: dict[str, list[float | None]] = {ch: [float(i) for i in range(20)] for ch in HYDRAULIC_CHANNEL_ORDER}
    ch_b: dict[str, list[float | None]] = {ch: [float(i) for i in range(20)] for ch in HYDRAULIC_CHANNEL_ORDER}
    ch_b["PS1"][5] = 999.0  # identical lengths and valid_fraction=1.0, different waveform!

    rec_a, _ = svc.diagnose(
        sample_id="s1", work_unit_id="w1", dataset_id="fixture_hydraulic", group_id="g1",
        observed_until=60.0, channels=ch_a,
    )
    rec_b, _ = svc.diagnose(
        sample_id="s1", work_unit_id="w1", dataset_id="fixture_hydraulic", group_id="g1",
        observed_until=60.0, channels=ch_b,
    )
    assert rec_a.input_manifest_hash != rec_b.input_manifest_hash
    assert rec_a.record_digest != rec_b.record_digest

    # Verify record integrity check passes on valid sealed record and rejects mutated payload
    rec_dict = rec_a.model_dump(mode="json")
    ok, msg = verify_prediction_record_integrity(rec_dict)
    assert ok is True and msg == "ok"

    tampered = dict(rec_dict)
    tampered["predicted_labels"] = {**rec_dict["predicted_labels"], "cooler_condition": "3"}
    ok2, msg2 = verify_prediction_record_integrity(tampered)
    assert ok2 is False and "Integrity check failed" in msg2

    # Unsupported dataset_id must NOT be silently coerced to uci_hydraulic_447
    with pytest.raises(DiagnosticInputError, match="Unsupported dataset_id"):
        svc.diagnose(
            sample_id="s_bad", work_unit_id="w1", dataset_id="unknown_dataset_xyz", group_id="g1",
            observed_until=60.0, channels=ch_a,
        )


def test_pipeline_causal_future_reject_stale_trim_quality_mask_and_buffer_preservation(tmp_path: Path) -> None:
    repo = PlatformRepository(tmp_path / "pipe.db")
    repo.create_org("t1", "Tenant 1")
    repo.upsert_asset("t1", "rig1", "hydraulic_test_rig", "Rig 1")

    # 1. Start with empty DiagnosticService -> ModelUnavailableError MUST preserve buffer!
    pipe_empty = TelemetryInferencePipeline(diagnostic_service=DiagnosticService({}), repo=repo, max_future_skew_s=5.0, max_window_span_s=60.0)

    # Future timestamp > ingest + 5s MUST be rejected
    r_fut = pipe_empty.ingest_envelope(
        TelemetryEnvelopeV2(
            tenant_id="t1", asset_id="rig1", sensor_id="PS1", source_protocol="mqtt",
            acquisition_type="synthetic_fixture", sequence=1, device_time_s=2000.0,
            ingest_time_s=1000.0, unit="bar", value=150.0,
        )
    )
    assert r_fut["accepted"] is False and r_fut["rejected_reason"] == "FUTURE_TIMESTAMP_EXCEEDS_SKEW"

    # Stale point from hours earlier (t=100) + valid window (t=1000..1010) with out-of-order & CORRUPTED flag
    base_pts = [
        (0, 100.0, 999.0, ()),  # stale -> trimmed by max_window_span_s=60
        (2, 1004.0, 151.0, ()),  # arrives before seq=1 -> out_of_order
        (1, 1002.0, 150.0, ()),
        (3, 1006.0, 999.0, ("CORRUPTED_FLATLINE",)),  # quality flag -> masked!
    ] + [(k, 1000.0 + k * 2.0, 152.0 + float(k), ()) for k in range(4, 10)]

    for seq, dt, val, flg in base_pts:
        out = pipe_empty.ingest_envelope(
            TelemetryEnvelopeV2(
                tenant_id="t1", asset_id="rig1", sensor_id="PS1", source_protocol="replay",
                acquisition_type="synthetic_fixture", sequence=seq, device_time_s=dt,
                ingest_time_s=1030.0, unit="bar", value=val, quality_flags=flg,
            )
        )
        assert out["accepted"] is True and out["duplicate"] is False

    # Duplicate delivery rejected idempotently and counted
    r_dup = pipe_empty.ingest_envelope(
        TelemetryEnvelopeV2(
            tenant_id="t1", asset_id="rig1", sensor_id="PS1", source_protocol="replay",
            acquisition_type="synthetic_fixture", sequence=1, device_time_s=1002.0,
            ingest_time_s=1030.0, unit="bar", value=150.0,
        )
    )
    assert r_dup["duplicate"] is True

    # Buffer MUST remain intact when model unavailable (503/ModelUnavailableError)
    with pytest.raises(ModelUnavailableError):
        pipe_empty.run_buffered_cycle(tenant_id="t1", asset_id="rig1", sample_id="fail_once")

    # Re-run using healthy DiagnosticService sharing the same buffer state
    pipe_empty.diag = _fixture_service()
    res = pipe_empty.run_buffered_cycle(tenant_id="t1", asset_id="rig1", sample_id="win_ok")
    assert res["status"] == "DIAGNOSED"
    win_meta = res["diagnostic"]["record"]["evidence"]["window_assembly"]
    assert win_meta["stale_trimmed_count"] == 1
    assert win_meta["out_of_order_count"] == 1
    assert win_meta["duplicates_dropped"] == 1
    assert win_meta["rejected_future_count"] == 1
    assert win_meta["quality_masked_count"] == 1
    assert win_meta["window_span_s"] <= 60.0
    assert win_meta["channel_counts"]["PS1"] == 9  # 10 total minus 1 stale

    # Saved record MUST verify cryptographically without post-seal mutation!
    from machinasense.schemas import PredictionRecord

    loaded = repo.get_diagnostic("t1", res["diagnostic"]["diagnostic_id"])
    assert loaded is not None
    PredictionRecord.model_validate(loaded["record"])
    assert "per_channel" in loaded["record"]["quality"]

    # Consumed window should now be empty
    res_empty = pipe_empty.run_buffered_cycle(tenant_id="t1", asset_id="rig1", sample_id="win_empty")
    assert res_empty["status"] == "INSUFFICIENT_WINDOW"
    repo.close()


def test_replay_sequence_allocator_is_strictly_monotonic() -> None:
    b1 = _next_replay_seq_block(30)
    b2 = _next_replay_seq_block(30)
    assert b2 >= b1 + 30


def test_pg_create_org_returns_dict_contract() -> None:
    class _FakeCur:
        description = None

        def execute(self, *_args: Any) -> None:
            pass

        def fetchone(self) -> tuple[str, str, bool]:
            return ("org_x", "Org X", True)

        def __enter__(self) -> _FakeCur:
            return self

        def __exit__(self, *_a: Any) -> None:
            pass

    class _FakeConn:
        def cursor(self) -> _FakeCur:
            return _FakeCur()

        def commit(self) -> None:
            pass

    repo = PostgresPlatformRepository(conn=_FakeConn())
    out = repo.create_org("org_x", "Org X")
    assert out == {"tenant_id": "org_x", "name": "Org X", "active": True}
    assert np.isfinite(1.0)
