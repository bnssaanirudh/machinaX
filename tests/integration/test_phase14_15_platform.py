"""Integration tests for Phase XIV platform (multi-tenancy, JWT, outbox DLQ, Prometheus) & Phase XV (twin, sim, CMMS, governance, offline agent)."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest
from fastapi.testclient import TestClient

from machinasense.digital_twin.asset_twin import build_hydraulic_rig_twin
from machinasense.digital_twin.fleet_simulator import FleetSimConfig, simulate_fleet_telemetry
from machinasense.edge.offline_agent import OfflineEdgeAgent
from machinasense.governance.lifecycle import ModelGovernanceWorkflow
from machinasense.integrations.cmms import build_cmms_advisory_export
from machinasense.schemas import PredictionRecord
from machinasense.serving.event_worker import OutboxEventWorker
from machinasense.serving.platform_api import create_platform_app


def test_multitenant_isolation_jwt_rbac_alerts_and_prometheus(tmp_path: Path) -> None:
    app = create_platform_app(db_path=tmp_path / "plat.db", jwt_secret="unit-test-secret-key-32bytes-min!", seed_demo_tenant=False)
    repo = app.state.repo
    repo.create_org("org_a", "Org A")
    repo.create_org("org_b", "Org B")
    repo.create_user("org_a", "alice", "StrongPassA!1", "org_admin")
    repo.create_user("org_b", "bob", "StrongPassB!2", "operator")
    repo.create_user("org_a", "eng_a", "StrongPassE!3", "reliability_engineer")
    repo.create_user("org_a", "root_a", "StrongPassR!4", "admin")
    repo.upsert_asset("org_a", "pump_a", "hydraulic_test_rig", "Pump A")
    repo.upsert_asset("org_b", "pump_b", "hydraulic_test_rig", "Pump B")
    app.state.twins[("org_a", "pump_a")] = build_hydraulic_rig_twin("org_a", "pump_a")
    app.state.governance.register_candidate("m_cand", "a" * 64, {"macro_f1": 0.85})

    client = TestClient(app)
    assert client.get("/v2/assets").status_code == 401

    tok_a = client.post("/v2/auth/login", json={"tenant_id": "org_a", "username": "alice", "password": "StrongPassA!1"}).json()["access_token"]
    tok_b = client.post("/v2/auth/login", json={"tenant_id": "org_b", "username": "bob", "password": "StrongPassB!2"}).json()["access_token"]
    tok_e = client.post("/v2/auth/login", json={"tenant_id": "org_a", "username": "eng_a", "password": "StrongPassE!3"}).json()["access_token"]
    tok_r = client.post("/v2/auth/login", json={"tenant_id": "org_a", "username": "root_a", "password": "StrongPassR!4"}).json()["access_token"]
    ha = {"Authorization": f"Bearer {tok_a}"}
    hb = {"Authorization": f"Bearer {tok_b}"}
    he = {"Authorization": f"Bearer {tok_e}"}
    hr = {"Authorization": f"Bearer {tok_r}"}

    # Cross-tenant isolation strictly enforced!
    assert client.get("/v2/assets?tenant_id=org_b", headers=ha).status_code == 403
    assert client.get("/v2/assets/pump_b", headers=ha).status_code == 404
    assert [a["asset_id"] for a in client.get("/v2/assets", headers=ha).json()["assets"]] == ["pump_a"]
    assert [a["asset_id"] for a in client.get("/v2/assets", headers=hb).json()["assets"]] == ["pump_b"]

    # Alerts advisory workflow + cross-tenant block
    alt = client.post("/v2/alerts", headers=hb, json={"asset_id": "pump_b", "severity": "WATCH", "reason_code": "DRIFT", "message": "Advisory"}).json()
    assert alt["advisory_only"] == 1
    assert client.patch(f"/v2/alerts/{alt['alert_id']}", headers=ha, json={"state": "ACKNOWLEDGED"}).status_code == 404
    assert client.patch(f"/v2/alerts/{alt['alert_id']}", headers=hb, json={"state": "ACKNOWLEDGED", "assignee": "bob"}).json()["state"] == "ACKNOWLEDGED"

    # Digital twin distinguishes simulated vs measured
    sim = client.post("/v2/digital-twin/pump_a/simulate", headers=ha, json={"load_factor": 1.3, "sensor_dropout_ratio": 0.6}).json()
    assert sim["state_origin"] == "simulated" and sim["measured"] is False and sim["simulated_advisory"] == "UNKNOWN"

    # CMMS export requires human approval & validates schema
    assert client.post("/v2/cmms/export", headers=he, json={"alert_id": "a1", "asset_id": "pump_a", "severity": "WATCH", "summary": "s", "evidence_digest": "0" * 64, "human_approved": False}).status_code == 403
    exp = client.post("/v2/cmms/export", headers=he, json={"alert_id": "a1", "asset_id": "pump_a", "severity": "WATCH", "summary": "Check valve", "evidence_digest": "0" * 64, "human_approved": True}).json()
    cmms_schema = json.loads(Path("schemas/cmms_advisory_export.v1.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(instance=exp, schema=cmms_schema)

    # Governance blocks automated promotion AND restricts promote to global admin (C221/C224)
    assert client.post("/v2/governance/models/transition", headers=hr, json={"model_id": "m_cand", "action": "promote", "automated": True}).status_code == 403
    assert client.post("/v2/governance/models/transition", headers=he, json={"model_id": "m_cand", "action": "validate"}).status_code == 200
    assert client.post("/v2/governance/models/transition", headers=he, json={"model_id": "m_cand", "action": "approve"}).status_code == 200
    assert client.post("/v2/governance/models/transition", headers=he, json={"model_id": "m_cand", "action": "promote"}).status_code == 403
    assert client.post("/v2/governance/models/transition", headers=hr, json={"model_id": "m_cand", "action": "promote"}).json()["state"] == "ACTIVE"

    # Logout revokes JWT
    client.post("/v2/auth/logout", headers=hb)
    assert client.get("/v2/assets", headers=hb).status_code == 401

    # Prometheus metrics endpoint live
    prom = client.get("/metrics")
    assert prom.status_code == 200 and "machinasense_v2_requests_total" in prom.text
    repo.close()


def test_outbox_retry_dead_letter_offline_agent_and_governance(tmp_path: Path) -> None:
    app = create_platform_app(db_path=tmp_path / "wk.db", jwt_secret="unit-test-secret-key-32bytes-min!", seed_demo_tenant=False)
    repo = app.state.repo
    repo.create_org("o1", "O1")
    envs = simulate_fleet_telemetry(FleetSimConfig(tenant_id="o1", n_assets=1, n_steps=3, seed=5, scenario="sensor_failure"))
    for e in envs[:2]:
        assert repo.insert_telemetry_idempotent(e) is True
        assert repo.insert_telemetry_idempotent(e) is False  # idempotent!

    wk = OutboxEventWorker(repo, max_attempts=2, base_backoff_s=0.0)
    def _fail(_p: dict) -> None:
        raise RuntimeError("downstream offline")
    r1 = wk.process_batch(_fail)
    assert r1["retried"] == 2
    r2 = wk.process_batch(_fail)
    assert r2["dead_letter"] == 2 and wk.counts()["DEAD_LETTER"] == 2

    # Offline-first edge agent queues & idempotently syncs after reconnect
    agent = OfflineEdgeAgent(tmp_path / "edge.db", asset_id="edge_rig_1", tenant_id="o1")
    assert agent.buffer_telemetry(envs[0]) is True
    assert agent.buffer_telemetry(envs[0]) is False
    pred = PredictionRecord(
        sample_id="s1", work_unit_id="w1", dataset_id="fixture_hydraulic", group_id="g1",
        observed_until=60.0, model_id="m", model_hash="0" * 64, input_manifest_hash="1" * 64,
        prediction_time="2026-12-20T00:00:00Z", component_probabilities={"cooler_condition": {"3": 0.1, "20": 0.1, "100": 0.8}},
        predicted_labels={"cooler_condition": "100"}, latency_ms=1.0,
    ).sealed()
    assert agent.buffer_prediction(pred) is True
    assert agent.pending_count() == 2
    res_off = agent.sync_when_online(lambda _k, _p: False)
    assert res_off["pending_remaining"] == 2
    res_on = agent.sync_when_online(lambda _k, _p: True)
    assert res_on["synced"] == 2 and res_on["pending_remaining"] == 0
    agent.close()

    # Governance auto-promote & CMMS missing human review blocked
    gw = ModelGovernanceWorkflow()
    gw.register_candidate("x", "f" * 64, {"macro_f1": 0.7})
    with pytest.raises(PermissionError):
        gw.promote("x", actor="bot", automated=True)
    with pytest.raises(PermissionError):
        build_cmms_advisory_export(tenant_id="o1", asset_id="a", alert_id="al", severity="HIGH", summary="s", evidence_digest="0" * 64, reviewed_by="", human_approved=False, model_id="m")
    repo.close()
