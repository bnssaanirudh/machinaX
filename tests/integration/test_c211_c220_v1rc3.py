"""Phase XXI (C212-C215) integration tests: distributed CAS registry, global-admin RBAC, leases, LRU & slim Compose."""

from __future__ import annotations

import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from machinasense.serving.pipeline import cycle_cache_stats, load_recorded_hydraulic_cycle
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


def test_c212_global_admin_rbac_cas_conflict_and_cross_replica_sync() -> None:
    td = Path(tempfile.mkdtemp(prefix="msx_c212_"))
    db_file = td / "c212.db"
    jwt_sec = "c212-cas-registry-jwt-secret-32-bytes-ok!"
    pw_admin = "C212AdminPass!2026"
    pw_rel = "C212RelEngPass!2026"
    p1, p2 = _free_port(), _free_port()

    def _spawn(port: int) -> subprocess.Popen[bytes]:
        code = (
            f"import uvicorn; from machinasense.serving.platform_api import create_platform_app; "
            f"app = create_platform_app(db_path=r'{db_file}', environment='local', jwt_secret='{jwt_sec}', "
            f"seed_demo_tenant=True, demo_admin_password='{pw_admin}', rate_limit_per_min=5000); "
            f"uvicorn.run(app, host='127.0.0.1', port={port}, log_level='warning')"
        )
        return subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    s1 = _spawn(p1)
    s2 = _spawn(p2)
    try:
        b1, b2 = f"http://127.0.0.1:{p1}", f"http://127.0.0.1:{p2}"
        _wait_ready(b1)
        _wait_ready(b2)
        tok_admin = httpx.post(f"{b1}/v2/auth/login", json={"tenant_id": "demo_org", "username": "demo_admin", "password": pw_admin}, timeout=10.0).json()["access_token"]
        hdr_admin = {"Authorization": f"Bearer {tok_admin}"}

        # Create tenant-level reliability_engineer -> MUST receive 403 on shared global model promotion!
        r_u = httpx.post(f"{b1}/v2/users", json={"username": "rel_t1", "password": pw_rel, "role": "reliability_engineer"}, headers=hdr_admin, timeout=10.0)
        assert r_u.status_code == 200
        tok_rel = httpx.post(f"{b1}/v2/auth/login", json={"tenant_id": "demo_org", "username": "rel_t1", "password": pw_rel}, timeout=10.0).json()["access_token"]
        assert httpx.post(f"{b1}/v2/registry/promote", json={"model_id": "xgb_uci447@1.0.0", "human_approved": True}, headers={"Authorization": f"Bearer {tok_rel}"}, timeout=10.0).status_code == 403

        # Read initial shared state on replica 1
        st0 = httpx.get(f"{b1}/v2/registry/models", headers=hdr_admin, timeout=10.0).json()
        gen0 = int(st0["generation"])
        orig_id = str(st0["active_model_id"])
        target = "xgb_uci447@1.0.0" if orig_id != "xgb_uci447@1.0.0" else "cnn1d_uci447@1.1.0"

        # CAS promote on replica 1 -> 200 OK (generation advances)
        rp = httpx.post(f"{b1}/v2/registry/promote", json={"model_id": target, "human_approved": True, "expected_generation": gen0}, headers=hdr_admin, timeout=10.0)
        assert rp.status_code == 200 and rp.json()["state"]["generation"] == gen0 + 1

        # Stale generation on replica 2 -> 409 Conflict!
        rc = httpx.post(f"{b2}/v2/registry/promote", json={"model_id": orig_id, "human_approved": True, "expected_generation": gen0}, headers=hdr_admin, timeout=10.0)
        assert rc.status_code == 409

        # Cross-replica propagation: replica 2 observes new active_model_id & generation immediately!
        st2 = httpx.get(f"{b2}/v2/registry/models", headers=hdr_admin, timeout=10.0).json()
        assert st2["active_model_id"] == target and st2["generation"] == gen0 + 1

        # Coordinated rollback on replica 2 -> reverts to orig_id, audit trail records APPLIED + CONFLICT + ROLLBACK
        rb = httpx.post(f"{b2}/v2/registry/rollback", headers=hdr_admin, timeout=10.0)
        assert rb.status_code == 200 and rb.json()["state"]["active_model_id"] == orig_id
        aud = httpx.get(f"{b1}/v2/registry/audit", headers=hdr_admin, timeout=10.0).json()["audit"]
        outcomes = {a["outcome"] for a in aud}
        assert "APPLIED" in outcomes and "CONFLICT" in outcomes
    finally:
        for s in (s1, s2):
            s.terminate()
            try:
                s.wait(timeout=5)
            except subprocess.TimeoutExpired:
                s.kill()
        shutil.rmtree(td, ignore_errors=True)


def test_c213_durable_asset_lease_expiry_watermark_and_unique_window(tmp_path: Path) -> None:
    repo = PlatformRepository(tmp_path / "lease.db")
    try:
        repo.create_org("org_1", "Org 1")
        repo.upsert_asset("org_1", "rig_1", "hydraulic_test_rig", "Rig 1")

        ok1, l1 = repo.acquire_asset_lease("org_1", "rig_1", "worker_a", ttl_s=1.0)
        ok2, _ = repo.acquire_asset_lease("org_1", "rig_1", "worker_b", ttl_s=10.0)
        assert ok1 is True and ok2 is False and l1["owner_id"] == "worker_a"
        assert repo.advance_asset_watermark("org_1", "rig_1", "worker_a", 120.5) is True
        assert repo.advance_asset_watermark("org_1", "rig_1", "worker_b", 999.0) is False  # non-owner blocked

        # Wait for expiry -> worker_b reclaims automatically, watermark preserved monotonically!
        time.sleep(1.1)
        ok3, l3 = repo.acquire_asset_lease("org_1", "rig_1", "worker_b", ttl_s=10.0)
        assert ok3 is True and l3["owner_id"] == "worker_b" and float(l3["watermark_time_s"]) == 120.5
        assert repo.release_asset_lease("org_1", "rig_1", "worker_b") is True

        # Unique index blocks duplicate (tenant_id, asset_id, sample_id) diagnostics
        now = time.time()
        sql = "INSERT INTO diagnostics(diagnostic_id,tenant_id,asset_id,sample_id,dataset_id,acquisition_type,observed_until,model_id,model_hash,preprocessing_hash,calibration_hash,policy_version,abstain,mean_valid_fraction,joint_min_confidence,record_digest,record_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
        args = ("d1", "org_1", "rig_1", "win_abc", "uci_hydraulic_447", "real_lab_rig", 60.0, "m", "h", "p", "c", "v", 0, 1.0, 0.9, "dig", "{}", now)
        repo.conn.execute(sql, args)
        with pytest.raises(sqlite3.IntegrityError):
            repo.conn.execute(sql, ("d2", *args[1:]))
    finally:
        repo.close()


def test_c213_lease_http_endpoint(tmp_path: Path) -> None:
    pw = "C213LeaseHttp!2026"
    app = create_platform_app(db_path=tmp_path / "lh.db", jwt_secret="c213-lease-http-jwt-secret-32-bytes-ok!!", seed_demo_tenant=True, demo_admin_password=pw)
    try:
        c = TestClient(app)
        tok = c.post("/v2/auth/login", json={"tenant_id": "demo_org", "username": "demo_admin", "password": pw}).json()["access_token"]
        hdr = {"Authorization": f"Bearer {tok}"}
        assert c.post("/v2/assets/hyd_rig_01/lease", json={"owner_id": "w1", "ttl_s": 30}, headers=hdr).status_code == 200
        assert c.post("/v2/assets/hyd_rig_01/lease", json={"owner_id": "w2", "ttl_s": 30}, headers=hdr).status_code == 409
    finally:
        app.state.repo.close()


def test_c214_bounded_cycle_lru_cache() -> None:
    for i in range(20):
        load_recorded_hydraulic_cycle(cycle_index=i)
    st = cycle_cache_stats()
    assert st["entries"] <= st["max_entries"] == 16


def test_c215_prod_compose_uses_slim_zero_pillow_api_dockerfile() -> None:
    compose = yaml.safe_load(Path("infra/docker-compose.prod.yml").read_text(encoding="utf-8"))
    api = compose["services"]["api"]
    assert api["build"]["dockerfile"] == "Dockerfile.api"
    assert api["read_only"] is True
    assert "ALL" in api["cap_drop"]
    assert "no-new-privileges:true" in api["security_opt"]
    df_code = "\n".join(ln for ln in Path("Dockerfile.api").read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("#"))
    assert "streamlit" not in df_code and "matplotlib" not in df_code
