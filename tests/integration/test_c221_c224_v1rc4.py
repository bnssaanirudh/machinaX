"""Phase XXII (C221-C224) integration tests: direct-inference cross-replica sync, fencing tokens & RBAC closure."""

from __future__ import annotations

import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from machinasense.serving.diagnostic_service import DiagnosticService, ModelUnavailableError
from machinasense.serving.platform_api import create_platform_app
from machinasense.storage.repository import PlatformRepository


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_ready(base: str, timeout_s: float = 35.0) -> None:
    dl = time.monotonic() + timeout_s
    while time.monotonic() < dl:
        try:
            if httpx.get(f"{base}/health", timeout=1.5).status_code == 200:
                return
        except Exception:
            time.sleep(0.2)
    raise RuntimeError(f"Replica failed to boot at {base}")


def test_c221_two_replica_inference_syncs_without_registry_endpoint() -> None:
    """Promote on replica A -> infer DIRECTLY on replica B (no /registry/models call!) -> verify model + generation."""
    td = Path(tempfile.mkdtemp(prefix="msx_c221_"))
    db_file = td / "c221.db"
    jwt_sec = secrets.token_hex(32)
    pw = secrets.token_hex(24)
    p1, p2 = _free_port(), _free_port()

    def _spawn(port: int) -> subprocess.Popen[bytes]:
        code = (
            f"import uvicorn; from machinasense.serving.platform_api import create_platform_app; "
            f"app = create_platform_app(db_path=r'{db_file}', environment='local', jwt_secret='{jwt_sec}', "
            f"seed_demo_tenant=True, demo_admin_password='{pw}', rate_limit_per_min=5000); "
            f"uvicorn.run(app, host='127.0.0.1', port={port}, log_level='warning')"
        )
        return subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    s1, s2 = _spawn(p1), _spawn(p2)
    try:
        b1, b2 = f"http://127.0.0.1:{p1}", f"http://127.0.0.1:{p2}"
        _wait_ready(b1)
        _wait_ready(b2)
        tok = httpx.post(f"{b1}/v2/auth/login", json={"tenant_id": "demo_org", "username": "demo_admin", "password": pw}, timeout=10.0).json()["access_token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        # 1. Initial inference on both replicas -> gen=1
        r1 = httpx.post(f"{b1}/v2/assets/hyd_rig_01/replay-recorded", json={"cycle_index": 0, "persist_telemetry": False}, headers=hdr, timeout=30.0).json()
        r2 = httpx.post(f"{b2}/v2/assets/hyd_rig_01/replay-recorded", json={"cycle_index": 1, "persist_telemetry": False}, headers=hdr, timeout=30.0).json()
        orig_model = r1["diagnostic"]["record"]["model_id"]
        assert r2["diagnostic"]["record"]["model_id"] == orig_model
        assert r1["diagnostic"]["record"]["evidence"]["registry_generation"] == 1
        assert r2["diagnostic"]["record"]["evidence"]["registry_generation"] == 1

        # 2. Promote different verified model via replica A
        target = "xgb_uci447@1.0.0" if orig_model != "xgb_uci447@1.0.0" else "cnn1d_uci447@1.1.0"
        pr = httpx.post(f"{b1}/v2/registry/promote", json={"model_id": target, "human_approved": True, "expected_generation": 1}, headers=hdr, timeout=10.0)
        assert pr.status_code == 200 and pr.json()["state"]["generation"] == 2

        # 3. Infer DIRECTLY on replica B (NEVER touching GET /v2/registry/models!)
        r2_after = httpx.post(f"{b2}/v2/assets/hyd_rig_01/replay-recorded", json={"cycle_index": 2, "persist_telemetry": False}, headers=hdr, timeout=30.0).json()
        assert r2_after["diagnostic"]["record"]["model_id"] == target
        assert r2_after["diagnostic"]["record"]["evidence"]["registry_generation"] == 2

        # 4. Rollback via replica A -> infer directly on replica B
        rb = httpx.post(f"{b1}/v2/registry/rollback", headers=hdr, timeout=10.0)
        assert rb.status_code == 200 and rb.json()["state"]["generation"] == 3
        r2_rb = httpx.post(f"{b2}/v2/assets/hyd_rig_01/replay-recorded", json={"cycle_index": 3, "persist_telemetry": False}, headers=hdr, timeout=30.0).json()
        assert r2_rb["diagnostic"]["record"]["model_id"] == orig_model
        assert r2_rb["diagnostic"]["record"]["evidence"]["registry_generation"] == 3
        # The first half arrives through the ordinary endpoint on replica A, then A dies.
        # Replica B must complete the same durable stream window, not its local half only.
        now = time.time()
        envelopes = [
            {"tenant_id": "demo_org", "asset_id": "hyd_rig_01", "sensor_id": "PS1",
             "source_protocol": "mqtt", "acquisition_type": "simulated_mqtt",
             "sequence": 990000 + i, "device_time_s": now + i, "ingest_time_s": now + i,
             "unit": "bar", "value": None, "quality_flags": ["MISSING"]}
            for i in range(8)
        ]
        for env in envelopes[:4]:
            reply = httpx.post(f"{b1}/v2/telemetry", json=env, headers=hdr, timeout=10.0)
            assert reply.status_code == 200 and reply.json()["accepted"]
        s1.terminate()
        s1.wait(timeout=10)
        batch = {"envelopes": envelopes[4:], "run_inference": True, "sample_id": "cross_replica_stream"}
        result = httpx.post(f"{b2}/v2/telemetry/batch", json=batch, headers=hdr, timeout=30.0)
        assert result.status_code == 200, result.text
        diagnosis = result.json()["pipeline"]
        assert diagnosis["status"] == "DIAGNOSED", diagnosis
        record = diagnosis["diagnostic"]["record"]
        assert record["evidence"]["window_assembly"]["channel_counts"]["PS1"] == 8
        assert record["evidence"]["synthetic_or_demo"] is True
        again = httpx.post(f"{b2}/v2/telemetry/batch", json=batch, headers=hdr, timeout=30.0)
        assert again.json()["duplicates"] == 4
        assert again.json()["pipeline"]["status"] == "INSUFFICIENT_WINDOW"

    finally:
        for s in (s1, s2):
            if s.poll() is None:
                s.terminate()
            try:
                s.wait(timeout=5)
            except subprocess.TimeoutExpired:
                s.kill()
        shutil.rmtree(td, ignore_errors=True)


def test_c221_fail_closed_on_missing_shared_registry_bundle(tmp_path: Path) -> None:
    repo = PlatformRepository(tmp_path / "fc.db")
    try:
        repo.ensure_registry_state("ghost_bundle@9.9.9")
        svc = DiagnosticService.from_default_registry(allow_unverified_empty=False)
        with pytest.raises(ModelUnavailableError, match="ghost_bundle@9.9.9"):
            svc.sync_active_from_store(repo)
    finally:
        repo.close()


def test_c222_fencing_token_blocks_expired_worker(tmp_path: Path) -> None:
    repo = PlatformRepository(tmp_path / "fence.db")
    try:
        repo.create_org("org_f", "Org F")
        repo.upsert_asset("org_f", "rig_f", "hydraulic_test_rig", "Rig F")
        ok1, l1 = repo.acquire_asset_lease("org_f", "rig_f", "w1", ttl_s=1.0)
        assert ok1 is True and int(l1["fencing_token"]) == 1
        time.sleep(1.1)
        ok2, l2 = repo.acquire_asset_lease("org_f", "rig_f", "w2", ttl_s=10.0)
        assert ok2 is True and int(l2["fencing_token"]) == 2
        # Stale worker w1 with token=1 MUST be rejected!
        assert repo.commit_fenced_window("org_f", "rig_f", "win_1", "w1", 1, 60.0) is False
        # Active worker w2 with token=2 succeeds once, duplicate window rejected!
        assert repo.commit_fenced_window("org_f", "rig_f", "win_1", "w2", 2, 60.0) is True
        assert repo.commit_fenced_window("org_f", "rig_f", "win_1", "w2", 2, 120.0) is False
        # Release -> re-acquire preserves watermark & increments fencing_token monotonically (never resets to 1!)
        assert repo.release_asset_lease("org_f", "rig_f", "w2") is True
        assert repo.commit_fenced_window("org_f", "rig_f", "win_2", "w2", 2, 120.0) is False
        ok3, l3 = repo.acquire_asset_lease("org_f", "rig_f", "w3", ttl_s=10.0)
        assert ok3 is True and int(l3["fencing_token"]) == 3 and float(l3["watermark_time_s"]) == 60.0
    finally:
        repo.close()


def test_c224_legacy_gov_audit_and_lease_security(tmp_path: Path) -> None:
    pw = secrets.token_hex(24)
    app = create_platform_app(db_path=tmp_path / "sec.db", jwt_secret=secrets.token_hex(32), seed_demo_tenant=True, demo_admin_password=pw)
    try:
        c = TestClient(app)
        assert c.get("/health").json()["version"] == "1.0.0-rc4"
        tok_a = c.post("/v2/auth/login", json={"tenant_id": "demo_org", "username": "demo_admin", "password": pw}).json()["access_token"]
        hdr_a = {"Authorization": f"Bearer {tok_a}"}
        rel_pw = secrets.token_hex(24)
        assert c.post("/v2/users", json={"username": "rel_sec", "password": rel_pw, "role": "reliability_engineer"}, headers=hdr_a).status_code == 200
        tok_r = c.post("/v2/auth/login", json={"tenant_id": "demo_org", "username": "rel_sec", "password": rel_pw}).json()["access_token"]
        hdr_r = {"Authorization": f"Bearer {tok_r}"}

        # Legacy governance promote & global registry audit require global admin
        assert c.post("/v2/governance/models/transition", json={"model_id": "xgb_uci447@1.0.0", "action": "promote"}, headers=hdr_r).status_code == 403
        assert c.get("/v2/registry/audit", headers=hdr_r).status_code == 403
        assert c.get("/v2/registry/audit", headers=hdr_a).status_code == 200

        # Input validation on lease TTL & owner_id
        assert c.post("/v2/assets/hyd_rig_01/lease", json={"ttl_s": 9999}, headers=hdr_a).status_code == 422
        assert c.post("/v2/assets/hyd_rig_01/lease", json={"owner_id": "bad owner!"}, headers=hdr_a).status_code == 422
        lr = c.post("/v2/assets/hyd_rig_01/lease", json={"owner_id": "w1", "ttl_s": 30}, headers=hdr_a)
        assert lr.status_code == 200 and lr.json()["lease"]["fencing_token"] == 1
        assert c.post("/v2/assets/hyd_rig_01/lease/commit", json={"owner_id": "w1", "window_id": "w_a", "fencing_token": 999, "watermark_time_s": 60.0}, headers=hdr_a).status_code == 409
        assert c.post("/v2/assets/hyd_rig_01/lease/commit", json={"owner_id": "w1", "window_id": "w_a", "fencing_token": 1, "watermark_time_s": 60.0}, headers=hdr_a).status_code == 200
    finally:
        app.state.repo.close()
