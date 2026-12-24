"""Phase XIX (C181-C200) integration & security contract tests."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from machinasense.schemas_v2 import TelemetryEnvelopeV2
from machinasense.serving.platform_api import create_platform_app
from machinasense.serving.platform_worker import ShardedTelemetryDispatcher
from machinasense.storage.repository import PlatformRepository


def _env(tenant: str, asset: str, seq: int, val: float = 100.0) -> TelemetryEnvelopeV2:
    return TelemetryEnvelopeV2(
        tenant_id=tenant,
        asset_id=asset,
        sensor_id="PS1",
        sequence=seq,
        device_time_s=float(seq),
        ingest_time_s=time.time(),
        unit="bar",
        value=val,
        source_protocol="replay",
        acquisition_type="real_lab_rig",
    )


def test_c182_sharded_dispatcher_fifo_ordering_and_backpressure() -> None:
    seen: dict[str, list[int]] = {}
    lock = threading.Lock()
    gate = threading.Event()

    def handler(e: TelemetryEnvelopeV2) -> None:
        gate.wait(timeout=2.0)
        with lock:
            seen.setdefault(e.asset_id, []).append(e.sequence)

    disp = ShardedTelemetryDispatcher(handler, n_workers=4, max_queue_per_worker=16)
    disp.start()
    try:
        for seq in range(1, 13):
            assert disp.submit(_env("t1", "hyd_rig_01", seq)) is True
            assert disp.submit(_env("t1", "hyd_rig_02", seq)) is True
        gate.set()
        disp.flush(timeout_s=5.0)
        assert seen["hyd_rig_01"] == list(range(1, 13))
        assert seen["hyd_rig_02"] == list(range(1, 13))
        m = disp.metrics()
        assert m["processed"] == 24 and m["handler_errors"] == 0 and m["queue_depth_total"] == 0
    finally:
        gate.set()
        disp.stop(timeout_s=5.0)

    # Backpressure rejection when worker queue is saturated
    block = threading.Event()
    bp_disp = ShardedTelemetryDispatcher(lambda _e: block.wait(timeout=2.0), n_workers=1, max_queue_per_worker=2)
    bp_disp.start()
    try:
        accepted = sum(1 for i in range(6) if bp_disp.submit(_env("t1", "a1", i)))
        assert accepted <= 3  # 1 in-flight + 2 queued
        assert bp_disp.metrics()["backpressure_rejected"] >= 3
    finally:
        block.set()
        bp_disp.stop(timeout_s=5.0)


def test_c188_composite_indexes_used_in_explain_plan(tmp_path: Path) -> None:
    repo = PlatformRepository(tmp_path / "c188.db")
    try:
        plan_assets = repo.explain_query("SELECT asset_id FROM assets WHERE tenant_id=? AND status=?", ("t1", "WATCH"))
        assert any("idx_assets_tenant_status" in str(r.get("detail", "")) for r in plan_assets)

        plan_diags = repo.explain_query(
            "SELECT diagnostic_id FROM diagnostics WHERE tenant_id=? AND model_id=? ORDER BY created_at DESC LIMIT 5",
            ("t1", "cnn1d_uci447@1.1.0"),
        )
        assert any("idx_diagnostics_tenant_model_time" in str(r.get("detail", "")) for r in plan_diags)

        plan_inc = repo.explain_query(
            "SELECT incident_id FROM incident_reports WHERE tenant_id=? AND state=? ORDER BY created_at DESC LIMIT 5",
            ("t1", "OPEN"),
        )
        assert any("idx_incidents_tenant_state_time" in str(r.get("detail", "")) for r in plan_inc)

        plan_alerts = repo.explain_query(
            "SELECT alert_id FROM alerts WHERE tenant_id=? AND asset_id=? AND state=? ORDER BY created_at DESC LIMIT 5",
            ("t1", "a1", "OPEN"),
        )
        assert any("idx_alerts_tenant_asset_state" in str(r.get("detail", "")) for r in plan_alerts)

        with pytest.raises(ValueError, match="read-only"):
            repo.explain_query("DELETE FROM assets")
    finally:
        repo.close()


def test_c184_c187_c189_security_headers_correlation_observability_and_openapi(tmp_path: Path) -> None:
    pw = "V1SecTestPassword!2026"
    app = create_platform_app(
        db_path=tmp_path / "c187.db",
        jwt_secret="v1-integration-ephemeral-jwt-secret-32b!!",
        seed_demo_tenant=True,
        demo_admin_password=pw,
        rate_limit_per_min=50,
        max_body_bytes=4096,
    )
    try:
        client = TestClient(app)

        # Correlation ID echoed & security headers present on /health
        r_h = client.get("/health", headers={"X-Request-ID": "req-abc-123"})
        assert r_h.status_code == 200
        assert r_h.json()["version"] == "1.0.0-rc4"
        assert r_h.headers["x-request-id"] == "req-abc-123"
        assert r_h.headers["x-content-type-options"] == "nosniff"
        assert r_h.headers["x-frame-options"] == "DENY"
        assert r_h.headers["referrer-policy"] == "no-referrer"
        assert "permissions-policy" in r_h.headers

        # Generated request ID when omitted + no-store on /v2/auth/*
        r_login = client.post("/v2/auth/login", json={"tenant_id": "demo_org", "username": "demo_admin", "password": pw})
        assert r_login.status_code == 200
        assert r_login.headers["x-request-id"]
        assert r_login.headers["cache-control"] == "no-store"
        tok = r_login.json()["access_token"]
        hdrs = {"Authorization": f"Bearer {tok}"}

        # Structured sanitized 422 validation error envelope
        r_bad = client.post("/v2/auth/login", json={"tenant_id": "demo_org"})
        assert r_bad.status_code == 422
        body = r_bad.json()
        assert body["error"]["code"] == "VALIDATION_ERROR"
        assert body["error"]["request_id"]

        # Oversized payload rejected with 413
        r_big = client.post(
            "/v2/auth/login",
            content=b'{"x":"' + b"a" * 5000 + b'"}',
            headers={"Content-Type": "application/json"},
        )
        assert r_big.status_code == 413
        assert r_big.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"

        # Live observability summary (C184)
        r_obs = client.get("/v2/observability/summary", headers=hdrs)
        assert r_obs.status_code == 200
        obs = r_obs.json()
        assert obs["db_healthy"] is True
        assert obs["actuation_enabled"] is False
        assert "abstention_rate_recent" in obs
        assert "open_alerts" in obs and "open_incidents" in obs

        # Prometheus scrape includes new C184 metrics
        prom = client.get("/metrics").text
        assert "machinasense_v2_models_loaded" in prom
        assert "machinasense_v2_rate_limited_total" in prom

        # OpenAPI contract check (C189)
        schema = client.get("/openapi.json").json()
        assert schema["info"]["version"] == "1.0.0-rc4"
        assert "/v2/observability/summary" in schema["paths"]
        assert "/v2/incidents" in schema["paths"]
    finally:
        app.state.repo.close()


def test_c187_sliding_window_rate_limit_429(tmp_path: Path) -> None:
    app = create_platform_app(
        db_path=tmp_path / "rl.db",
        jwt_secret="v1-ratelimit-ephemeral-jwt-secret-32b!!",
        seed_demo_tenant=False,
        rate_limit_per_min=3,
    )
    try:
        client = TestClient(app)
        codes = [client.get("/health").status_code for _ in range(4)]
        assert codes == [200, 200, 200, 429]
    finally:
        app.state.repo.close()
