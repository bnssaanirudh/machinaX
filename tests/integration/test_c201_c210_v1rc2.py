"""Phase XX (C201-C210) integration tests: zero-pickle bundles, atomic promote/rollback, 2-process consistency, batching & demo reset."""

from __future__ import annotations

import shutil
import socket
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from machinasense.schemas_v2 import TelemetryEnvelopeV2
from machinasense.serving.diagnostic_service import DiagnosticService
from machinasense.serving.pipeline import load_recorded_hydraulic_cycle
from machinasense.serving.platform_api import create_platform_app
from machinasense.storage.repository import PlatformRepository


def test_c202_all_three_zero_pickle_bundles_verify_and_abstain() -> None:
    reg_root = Path("artifacts/registry")
    assert not list(reg_root.rglob("*.pkl")) and not list(reg_root.rglob("*.joblib"))
    svc = DiagnosticService.from_default_registry(reg_root, allow_unverified_empty=False)
    ids = {m["model_id"] for m in svc.list_models()}
    assert {"cnn1d_uci447@1.1.0", "xgb_uci447@1.0.0", "ensemble_uci447@1.0.0"}.issubset(ids)

    miss = load_recorded_hydraulic_cycle(cycle_index=0, corrupt_mode="all_missing")
    for mid in ("cnn1d_uci447@1.1.0", "xgb_uci447@1.0.0", "ensemble_uci447@1.0.0"):
        rec, out = svc.diagnose(
            sample_id=f"c202_miss_{mid}",
            work_unit_id="u",
            dataset_id=miss["dataset_id"],
            group_id="g",
            observed_until=60.0,
            channels=miss["channels"],
            masks=miss["masks"],
            model_id=mid,
            compute_attribution=True,
        )
        assert rec.abstain is True
        assert all(v == "UNKNOWN" for v in rec.predicted_labels.values())
        assert out["attribution"]["method"] == "per_channel_mask_occlusion_l1_batched"
        assert out["attribution"]["causal_claim"] is False


def test_c203_atomic_promote_rollback_and_provenance(tmp_path: Path) -> None:
    reg_copy = tmp_path / "registry"
    shutil.copytree("artifacts/registry", reg_copy)
    svc = DiagnosticService.from_default_registry(reg_copy, allow_unverified_empty=False)
    cyc = load_recorded_hydraulic_cycle(cycle_index=0)

    r1, _ = svc.diagnose(
        sample_id="c203_pre", work_unit_id="u", dataset_id=cyc["dataset_id"], group_id="g",
        observed_until=60.0, channels=cyc["channels"], masks=cyc["masks"],
    )
    orig_id = r1.model_id
    target = "ensemble_uci447@1.0.0" if orig_id != "ensemble_uci447@1.0.0" else "cnn1d_uci447@1.1.0"
    svc.promote_active_model(target)
    r2, _ = svc.diagnose(
        sample_id="c203_post", work_unit_id="u", dataset_id=cyc["dataset_id"], group_id="g",
        observed_until=120.0, channels=cyc["channels"], masks=cyc["masks"],
    )
    assert r1.model_id == orig_id and r2.model_id == target
    rb = svc.rollback_active_model()
    assert rb["active"] == orig_id
    r3, _ = svc.diagnose(
        sample_id="c203_rb", work_unit_id="u", dataset_id=cyc["dataset_id"], group_id="g",
        observed_until=180.0, channels=cyc["channels"], masks=cyc["masks"],
    )
    assert r3.model_id == orig_id


def test_c203_c208_registry_api_and_demo_reset(tmp_path: Path, monkeypatch) -> None:
    pw = "C203ApiPass!2026"
    app = create_platform_app(
        db_path=tmp_path / "c203_api.db",
        jwt_secret="c203-api-ephemeral-jwt-secret-32-bytes!!",
        seed_demo_tenant=True,
        demo_admin_password=pw,
    )
    try:
        c = TestClient(app)
        assert c.get("/health").json()["version"] == "1.0.0-rc4"
        tok = c.post("/v2/auth/login", json={"tenant_id": "demo_org", "username": "demo_admin", "password": pw}).json()["access_token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        rm = c.get("/v2/registry/models", headers=hdr)
        assert rm.status_code == 200 and len(rm.json()["loaded_models"]) >= 1

        # Promotion requires explicit human_approved=true
        rp_bad = c.post("/v2/registry/promote", json={"model_id": "ensemble_uci447@1.0.0", "human_approved": False}, headers=hdr)
        assert rp_bad.status_code == 403

        # Demo reset allowed in local mode, denied in production mode
        assert c.post("/v2/demo/reset", headers=hdr).status_code == 200
        monkeypatch.setenv("MACHINASENSE_ENV", "production")
        assert c.post("/v2/demo/reset", headers=hdr).status_code == 403
    finally:
        app.state.repo.close()


def test_c206_batch_telemetry_idempotency(tmp_path: Path) -> None:
    repo = PlatformRepository(tmp_path / "batch.db")
    try:
        repo.create_org("t1", "T1")
        repo.upsert_asset("t1", "a1", "hydraulic_test_rig", "A1")
        now_s = time.time()
        envs = [
            TelemetryEnvelopeV2(
                tenant_id="t1", asset_id="a1", sensor_id="PS1", source_protocol="replay",
                acquisition_type="real_lab_rig", sequence=i, device_time_s=now_s + i,
                ingest_time_s=now_s + i, unit="bar", value=150.0 + i,
            )
            for i in range(1, 21)
        ]
        assert repo.insert_telemetry_batch(envs) == 20
        assert repo.insert_telemetry_batch(envs) == 0  # idempotent duplicate pass
        assert len(repo.query_telemetry("t1", "a1", limit=100)) == 20
    finally:
        repo.close()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_ready(base: str, timeout_s: float = 25.0) -> None:
    dl = time.monotonic() + timeout_s
    while time.monotonic() < dl:
        try:
            if httpx.get(f"{base}/health", timeout=1.5).status_code == 200:
                return
        except Exception:
            time.sleep(0.2)
    raise RuntimeError(f"Replica failed to boot at {base}")


def test_c205_two_separate_os_processes_shared_wal_consistency() -> None:
    """Spawns TWO distinct uvicorn OS processes sharing one SQLite WAL DB and checks idempotency."""
    td = Path(tempfile.mkdtemp(prefix="msx_c205_"))
    db_file = td / "shared_wal.db"
    jwt_sec = "c205-shared-wal-jwt-secret-32-bytes-min!"
    pw = "C205ReplicaPass!2026"
    p1, p2 = _free_port(), _free_port()

    logs = [td / "s1.log", td / "s2.log"]
    fhs = [p.open("w", encoding="utf-8") for p in logs]

    def _spawn(port: int, fh) -> subprocess.Popen[bytes]:
        code = (
            f"import uvicorn; from machinasense.serving.platform_api import create_platform_app; "
            f"app = create_platform_app(db_path=r'{db_file}', environment='local', jwt_secret='{jwt_sec}', "
            f"seed_demo_tenant=True, demo_admin_password='{pw}', rate_limit_per_min=5000); "
            f"uvicorn.run(app, host='127.0.0.1', port={port}, log_level='warning')"
        )
        return subprocess.Popen([sys.executable, "-c", code], stdout=fh, stderr=subprocess.STDOUT)

    s1 = _spawn(p1, fhs[0])
    s2 = _spawn(p2, fhs[1])
    try:
        b1, b2 = f"http://127.0.0.1:{p1}", f"http://127.0.0.1:{p2}"
        try:
            _wait_ready(b1, timeout_s=30.0)
            _wait_ready(b2, timeout_s=30.0)
        except Exception as exc:
            for fh in fhs:
                fh.flush()
            raise RuntimeError(f"s1={logs[0].read_text()[-600:]}\ns2={logs[1].read_text()[-600:]}") from exc
        tok = httpx.post(f"{b1}/v2/auth/login", json={"tenant_id": "demo_org", "username": "demo_admin", "password": pw}, timeout=10.0).json()["access_token"]
        hdr = {"Authorization": f"Bearer {tok}"}
        now_s = time.time()

        # Both separate processes concurrently receive the SAME 20 sequence numbers (expected: exactly 20 inserted, 20 duplicates)
        def _send(pair: tuple[str, int]) -> bool:
            base, seq = pair
            env = {
                "tenant_id": "demo_org", "asset_id": "hyd_rig_01", "sensor_id": "PS1",
                "source_protocol": "mqtt", "acquisition_type": "simulated_mqtt",
                "sequence": 99000 + seq, "device_time_s": now_s + seq, "ingest_time_s": now_s + seq,
                "unit": "bar", "value": 155.0 + seq,
            }
            r = httpx.post(f"{base}/v2/telemetry", json=env, headers=hdr, timeout=10.0)
            assert r.status_code == 200
            return bool(r.json()["duplicate"])

        pairs = [(b1 if i % 2 == 0 else b2, seq) for seq in range(20) for i in range(2)]
        with ThreadPoolExecutor(max_workers=6) as ex:
            dups = list(ex.map(_send, pairs))
        assert dups.count(False) == 20 and dups.count(True) == 20

        # Cross-process read visibility: replica 2 sees all 20 sequences written across both processes
        pts = httpx.get(f"{b2}/v2/telemetry/hyd_rig_01?sensor_id=PS1&limit=200", headers=hdr, timeout=10.0).json()["points"]
        got_seqs = {int(p["sequence"]) for p in pts if int(p["sequence"]) >= 99000}
        assert got_seqs == set(range(99000, 99020))

        # Logout/revoke on replica 1 immediately rejects token on replica 2 (shared persistent revocation!)
        assert httpx.post(f"{b1}/v2/auth/logout", headers=hdr, timeout=10.0).status_code == 200
        assert httpx.get(f"{b2}/v2/assets", headers=hdr, timeout=10.0).status_code == 401
    finally:
        for s in (s1, s2):
            s.terminate()
            try:
                s.wait(timeout=5)
            except subprocess.TimeoutExpired:
                s.kill()
        for fh in fhs:
            fh.close()
        shutil.rmtree(td, ignore_errors=True)
