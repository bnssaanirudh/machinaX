"""W37/W39 security, JWT abuse resistance, cross-tenant IDOR, and authenticated load tests."""

from __future__ import annotations

import json
import time
from pathlib import Path

import jwt
import numpy as np
from fastapi.testclient import TestClient

from machinasense.serving.auth import JWTAuthService
from machinasense.serving.platform_api import create_platform_app


def test_w37_jwt_tamper_expiry_wrong_issuer_and_idor(tmp_path: Path) -> None:
    secret = "w37-ephemeral-test-secret-32bytes-minimum!"
    app = create_platform_app(db_path=tmp_path / "w37.db", jwt_secret=secret, seed_demo_tenant=False)
    repo = app.state.repo
    repo.create_org("tenant_a", "Tenant A")
    repo.create_org("tenant_b", "Tenant B")
    repo.create_user("tenant_a", "alice", "StrongPass!A1", "viewer")
    repo.create_user("tenant_b", "bob", "StrongPass!B2", "operator")
    repo.upsert_asset("tenant_b", "secret_rig_b", "hydraulic_test_rig", "Rig B")
    alt_b = repo.create_alert("tenant_b", "secret_rig_b", "HIGH", "DRIFT", "Sensitive B alert")

    client = TestClient(app)
    tok_a = client.post("/v2/auth/login", json={"tenant_id": "tenant_a", "username": "alice", "password": "StrongPass!A1"}).json()["access_token"]
    ha = {"Authorization": f"Bearer {tok_a}"}

    # Tampered signature MUST fail 401
    bad_sig = tok_a[:-4] + ("AAAA" if tok_a[-4:] != "AAAA" else "BBBB")
    assert client.get("/v2/assets", headers={"Authorization": f"Bearer {bad_sig}"}).status_code == 401

    # Wrong issuer JWT MUST fail 401
    wrong_iss = jwt.encode(
        {"sub": "u1", "tenant_id": "tenant_a", "role": "admin", "iss": "evil-issuer", "iat": int(time.time()), "exp": int(time.time()) + 300, "jti": "j1"},
        secret,
        algorithm="HS256",
    )
    assert client.get("/v2/assets", headers={"Authorization": f"Bearer {wrong_iss}"}).status_code == 401

    # Expired JWT MUST fail 401
    exp_tok = jwt.encode(
        {"sub": "u1", "tenant_id": "tenant_a", "role": "admin", "iss": "machinasense-x", "iat": int(time.time()) - 600, "exp": int(time.time()) - 10, "jti": "j2"},
        secret,
        algorithm="HS256",
    )
    assert client.get("/v2/assets", headers={"Authorization": f"Bearer {exp_tok}"}).status_code == 401

    # Direct-object IDOR / privilege escalation MUST fail 403/404
    assert client.get("/v2/assets/secret_rig_b", headers=ha).status_code == 404
    assert client.patch(f"/v2/alerts/{alt_b['alert_id']}", headers=ha, json={"state": "RESOLVED"}).status_code == 403  # viewer role < operator
    assert client.post("/v2/users", headers=ha, json={"username": "eve", "password": "Password!123", "role": "admin"}).status_code == 403

    # Production mode without DSN MUST fail closed
    import pytest
    with pytest.raises(RuntimeError, match="Production environment requires MACHINASENSE_DATABASE_URL"):
        create_platform_app(environment="production", dsn="", jwt_secret=secret, seed_demo_tenant=False)

    # Secret-key sanity: ephemeral auth service generates distinct random keys
    a1, a2 = JWTAuthService(), JWTAuthService()
    assert a1.ephemeral_secret and a2.ephemeral_secret and a1._secret != a2._secret
    repo.close()


def test_w39_authenticated_api_load_and_prometheus_evidence(tmp_path: Path) -> None:
    app = create_platform_app(db_path=tmp_path / "w39.db", jwt_secret="w39-ephemeral-test-secret-32bytes-minimum!", seed_demo_tenant=False)
    repo = app.state.repo
    repo.create_org("load_org", "Load Org")
    repo.create_user("load_org", "load_op", "LoadPass!123", "operator")
    repo.upsert_asset("load_org", "rig_01", "hydraulic_test_rig", "Rig 01")
    client = TestClient(app)
    tok = client.post("/v2/auth/login", json={"tenant_id": "load_org", "username": "load_op", "password": "LoadPass!123"}).json()["access_token"]
    hdr = {"Authorization": f"Bearer {tok}"}

    lats = []
    t0_all = time.perf_counter()
    n_req = 120
    for i in range(n_req):
        t0 = time.perf_counter()
        r = client.post(
            "/v2/telemetry",
            headers=hdr,
            json={
                "tenant_id": "load_org",
                "asset_id": "rig_01",
                "sensor_id": "PS1",
                "source_protocol": "json",
                "acquisition_type": "synthetic_fixture",
                "sequence": i + 1,
                "device_time_s": float(1000 + i),
                "ingest_time_s": float(1000.1 + i),
                "unit": "bar",
                "value": 155.0 + (i % 5),
            },
        )
        assert r.status_code == 200
        lats.append((time.perf_counter() - t0) * 1000.0)
    tot_s = time.perf_counter() - t0_all
    prom = client.get("/metrics")
    assert prom.status_code == 200 and "machinasense_v2_requests_total" in prom.text
    arr = np.asarray(lats)
    rep = {
        "n_requests": n_req,
        "total_s": round(tot_s, 3),
        "rps": round(n_req / max(tot_s, 1e-9), 1),
        "p50_ms": round(float(np.percentile(arr, 50)), 3),
        "p95_ms": round(float(np.percentile(arr, 95)), 3),
        "p99_ms": round(float(np.percentile(arr, 99)), 3),
        "db_rows": len(repo.query_telemetry("load_org", "rig_01", limit=200)),
        "note": "In-process TestClient + SQLite authenticated load (not multi-worker network benchmark).",
    }
    assert rep["db_rows"] == n_req
    out_p = tmp_path / "w39_auth_load.json"
    out_p.write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
    assert json.loads(out_p.read_text(encoding="utf-8"))["db_rows"] == n_req
    repo.close()
