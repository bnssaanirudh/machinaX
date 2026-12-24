"""Regression tests for genuine stream execution, not only lease primitives."""
import secrets
import time
from pathlib import Path

import pytest

from machinasense.schemas import PredictionRecord
from machinasense.schemas_v2 import TelemetryEnvelopeV2
from machinasense.serving.diagnostic_service import DiagnosticService
from machinasense.serving.pipeline import TelemetryInferencePipeline
from machinasense.storage.repository import PlatformRepository


def env(seq: int, stamp: float) -> TelemetryEnvelopeV2:
    return TelemetryEnvelopeV2(
        tenant_id="t1", asset_id="rig1", sensor_id="PS1", sequence=seq,
        device_time_s=stamp, ingest_time_s=stamp, unit="bar", value=None,
        source_protocol="mqtt", acquisition_type="simulated_mqtt", quality_flags=("MISSING",),
    )


def test_stream_fenced_transaction_rolls_back_and_recovers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = tmp_path / "stream.db"
    a, b = PlatformRepository(db), PlatformRepository(db)
    a.create_org("t1", "Tenant")
    a.upsert_asset("t1", "rig1", "hydraulic_test_rig", "Rig")
    svc = DiagnosticService.from_default_registry(allow_unverified_empty=False)
    pa = TelemetryInferencePipeline(diagnostic_service=svc, repo=a)
    pb = TelemetryInferencePipeline(diagnostic_service=svc, repo=b)
    for i in range(8):
        (pa if i < 4 else pb).ingest_envelope(env(i, 1000 + i))
    assert b.pending_stream_events("t1", "rig1", 2000)[1] == 8
    saved_alert = b.create_alert

    def fail_alert(*args: object, **kwargs: object) -> None:
        raise RuntimeError("injected alert write failure")

    monkeypatch.setattr(b, "create_alert", fail_alert)
    with pytest.raises(RuntimeError, match="injected alert"):
        pb.run_buffered_cycle(tenant_id="t1", asset_id="rig1", sample_id="first", compute_attribution=False)
    assert not a.list_diagnostics("t1")
    assert not a.list_alerts("t1")
    assert a.pending_stream_events("t1", "rig1", 2000)[1] == 8
    monkeypatch.setattr(b, "create_alert", saved_alert)
    result = pb.run_buffered_cycle(tenant_id="t1", asset_id="rig1", sample_id="retry", compute_attribution=False)
    assert result["status"] == "DIAGNOSED"
    record = PredictionRecord.model_validate(result["diagnostic"]["record"])
    assert record.evidence["synthetic_or_demo"] is True
    assert record.evidence["window_assembly"]["channel_counts"]["PS1"] == 8
    assert len(a.list_diagnostics("t1")) == len(a.list_alerts("t1")) == 1
    assert a.pending_stream_events("t1", "rig1", 2000)[1] == 0
    assert pa.run_buffered_cycle(tenant_id="t1", asset_id="rig1", sample_id="duplicate")["status"] == "INSUFFICIENT_WINDOW"
    a.close()
    b.close()


def test_late_arrival_during_inference_invalidates_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = tmp_path / "stream.db"
    a, b = PlatformRepository(db), PlatformRepository(db)
    a.create_org("t1", "Tenant")
    a.upsert_asset("t1", "rig1", "hydraulic_test_rig", "Rig")
    svc = DiagnosticService.from_default_registry(allow_unverified_empty=False)
    pa = TelemetryInferencePipeline(diagnostic_service=svc, repo=a)
    pb = TelemetryInferencePipeline(diagnostic_service=svc, repo=b)
    for i in range(8):
        pa.ingest_envelope(env(i, 1000 + i))
    original = a.persist_fenced_diagnostic

    def late_arrival(**kwargs: object):
        assert pb.ingest_envelope(env(99, 1003.5))["accepted"] is True
        return original(**kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(a, "persist_fenced_diagnostic", late_arrival)
    result = pa.run_buffered_cycle(tenant_id="t1", asset_id="rig1", sample_id="first", compute_attribution=False)
    assert result["status"] == "WINDOW_COMMIT_CONFLICT"
    assert not b.list_diagnostics("t1")
    assert b.pending_stream_events("t1", "rig1", 2000)[1] == 9
    monkeypatch.setattr(a, "persist_fenced_diagnostic", original)
    res = pb.run_buffered_cycle(tenant_id="t1", asset_id="rig1", sample_id="retry", compute_attribution=False)
    assert res["diagnostic"]["record"]["evidence"]["window_assembly"]["channel_counts"]["PS1"] == 9
    assert len(a.list_diagnostics("t1")) == 1
    a.close()
    b.close()


def test_expired_same_owner_never_reuses_fence(tmp_path: Path) -> None:
    repo = PlatformRepository(tmp_path / "lease.db")
    repo.create_org("t1", "Tenant")
    repo.upsert_asset("t1", "rig1", "hydraulic_test_rig", "Rig")
    ok, old = repo.acquire_asset_lease("t1", "rig1", "worker", ttl_s=1)
    assert ok
    time.sleep(1.05)
    ok, new = repo.acquire_asset_lease("t1", "rig1", "worker", ttl_s=5)
    assert ok and new["fencing_token"] == old["fencing_token"] + 1
    assert not repo.commit_fenced_window("t1", "rig1", "old", "worker", old["fencing_token"], 100)
    repo.close()


def test_shared_rate_limit_two_api_instances(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from machinasense.serving.platform_api import create_platform_app

    config = dict(db_path=tmp_path / "limit.db", jwt_secret=secrets.token_hex(32),
                  seed_demo_tenant=False, rate_limit_per_min=3, environment="local")
    a, b = create_platform_app(**config), create_platform_app(**config)
    try:
        ca, cb = TestClient(a), TestClient(b)
        # Unauthenticated requests still count toward the admission budget.
        assert [c.get("/v2/assets").status_code for c in (ca, cb, ca, cb)] == [401, 401, 401, 429]
        assert ca.get("/health").status_code == 200
    finally:
        a.state.repo.close()
        b.state.repo.close()

def test_worker_recovers_without_new_request_and_expires_only_partial(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from machinasense.serving.stream_worker import drain

    repo = PlatformRepository(tmp_path / "worker.db")
    repo.create_org("t1", "Tenant")
    repo.upsert_asset("t1", "rig1", "hydraulic_test_rig", "Rig")
    svc = DiagnosticService.from_default_registry(allow_unverified_empty=False)
    pipe = TelemetryInferencePipeline(diagnostic_service=svc,repo=repo)
    app = SimpleNamespace(state=SimpleNamespace(repo=repo,pipeline=pipe))
    for i in range(8):
        pipe.ingest_envelope(env(i,1000+i*10))
    assert drain(app,retention_days=1)["DIAGNOSED"] == 1
    assert drain(app) == {}
    pipe.ingest_envelope(env(9,1200))
    drain(app)
    assert repo.pending_stream_events("t1","rig1",100)[1] == 1
    assert drain(app,retention_days=1)["EXPIRED_STAGING_ROWS"] == 1
    assert len(repo.list_diagnostics("t1")) == 1
    repo.close()
