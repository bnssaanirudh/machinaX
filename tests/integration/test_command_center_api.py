"""Integration tests for /v2/command-center/* API: auth, RBAC, tenant isolation, real inference, reports & reset."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from machinasense.serving.command_center_api import build_command_center_router
from machinasense.serving.incident_command import verify_report_digest
from machinasense.serving.platform_api import create_platform_app, create_platform_app_from_env


def test_command_center_end_to_end_auth_tenant_isolation_and_reports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MACHINASENSE_DATABASE_URL", raising=False)
    pw_a = "CommandCenterA!2026"
    pw_b = "CommandCenterB!2026"
    pw_v = "CommandCenterV!2026"
    app = create_platform_app(
        db_path=tmp_path / "cc.db",
        environment="local",
        jwt_secret="command-center-test-jwt-secret-32bytes!!",
        seed_demo_tenant=True,
        demo_admin_password=pw_a,
    )
    repo = app.state.repo
    try:
        repo.create_org("org_b", "Other Tenant")
        repo.create_user("org_b", "bob", pw_b, "org_admin")
        repo.upsert_asset("org_b", "hyd_rig_b", "hydraulic_test_rig", "Rig B")
        repo.upsert_asset("demo_org", "operational_rig", "hydraulic_test_rig", "Non-demo Rig")
        repo.create_user("demo_org", "viewer_a", pw_v, "viewer")

        c = TestClient(app)
        # Unauthenticated blocked
        assert c.get("/v2/command-center/scenarios").status_code == 401
        assert c.post("/v2/command-center/sessions", json={"asset_id": "hyd_rig_01"}).status_code == 401

        tok_a = c.post("/v2/auth/login", json={"tenant_id": "demo_org", "username": "demo_admin", "password": pw_a}).json()["access_token"]
        tok_b = c.post("/v2/auth/login", json={"tenant_id": "org_b", "username": "bob", "password": pw_b}).json()["access_token"]
        tok_v = c.post("/v2/auth/login", json={"tenant_id": "demo_org", "username": "viewer_a", "password": pw_v}).json()["access_token"]
        ha = {"Authorization": f"Bearer {tok_a}"}
        hb = {"Authorization": f"Bearer {tok_b}"}
        hv = {"Authorization": f"Bearer {tok_v}"}

        # Viewer can read scenarios/research, cannot create/run sessions
        assert len(c.get("/v2/command-center/scenarios", headers=hv).json()["scenarios"]) == 4
        assert c.get("/v2/command-center/research", headers=hv).json()["total_cycles"] == 2205
        assert c.post("/v2/command-center/sessions", json={"asset_id": "hyd_rig_01"}, headers=hv).status_code == 403

        # Simulation calls persist state/alerts; real assets and non-demo tenants
        # must be rejected before inference, even for a legacy persisted session.
        assert c.post("/v2/command-center/sessions", json={"asset_id": "hyd_rig_b"}, headers=hb).status_code == 403
        assert c.post("/v2/command-center/sessions", json={"asset_id": "operational_rig"}, headers=ha).status_code == 403
        demo_user = repo.get_user_by_username("demo_org", "demo_admin")
        assert demo_user is not None
        repo.create_demo_session(
            session_id="legacy_non_demo", tenant_id="demo_org", asset_id="operational_rig",
            title="Legacy session", created_by=demo_user["user_id"],
        )
        status_before = repo.get_asset("demo_org", "operational_rig")["status"]
        alerts_before = repo.list_alerts("demo_org")
        assert c.post("/v2/command-center/sessions/legacy_non_demo/run", json={"scenario_id": "all_sensors_missing"}, headers=ha).status_code == 403
        assert c.post("/v2/command-center/sessions/legacy_non_demo/reset", headers=ha).status_code == 403
        assert repo.get_asset("demo_org", "operational_rig")["status"] == status_before
        assert repo.list_alerts("demo_org") == alerts_before
        assert repo.list_demo_session_runs("demo_org", "legacy_non_demo") == []

        # The router fails closed unless a seeded local SQLite deployment opts in.
        locked_app = FastAPI()
        locked_app.include_router(build_command_center_router(
            repo=repo, auth=app.state.auth, diagnostic_service=app.state.diagnostic_service,
            pipeline=app.state.pipeline,
        ))
        locked = TestClient(locked_app)
        assert locked.post("/v2/command-center/sessions", json={"asset_id": "hyd_rig_01"}, headers=ha).status_code == 403
        assert locked.get("/v2/command-center/research", headers=ha).status_code == 200

        # Operator creates isolated session (XSS payload in title safely escaped in HTML report!)
        cs = c.post("/v2/command-center/sessions", json={"asset_id": "hyd_rig_01", "title": "Drill <script>xss()</script>"}, headers=ha)
        assert cs.status_code == 200
        sid = cs.json()["session"]["session_id"]
        assert locked.post(f"/v2/command-center/sessions/{sid}/run", json={"scenario_id": "baseline_clean"}, headers=ha).status_code == 403
        assert locked.post(f"/v2/command-center/sessions/{sid}/reset", headers=ha).status_code == 403

        # Cross-tenant isolation strictly returns 404
        assert c.get(f"/v2/command-center/sessions/{sid}", headers=hb).status_code == 404
        assert c.get(f"/v2/command-center/sessions/{sid}/report.json", headers=hb).status_code == 404
        assert c.get(f"/v2/command-center/sessions/{sid}/report.html", headers=hb).status_code == 404

        # Malformed scenario parameter rejected (422)
        assert c.post(f"/v2/command-center/sessions/{sid}/run", json={"scenario_id": "fake_mode"}, headers=ha).status_code == 422
        assert c.post(f"/v2/command-center/sessions/{sid}/run", json={"scenario_id": "baseline_clean", "severity": 9.9}, headers=ha).status_code == 422

        # 1. Run baseline_clean (real inference!)
        r_base = c.post(f"/v2/command-center/sessions/{sid}/run", json={"scenario_id": "baseline_clean", "cycle_index": 0, "seed": 42}, headers=ha)
        assert r_base.status_code == 200
        b_body = r_base.json()
        assert b_body["run"]["model_id"] == "ensemble_uci447@1.0.0"
        assert b_body["forced_vs_selective"]["computable"] is True
        diag_id = b_body["run"]["diagnostic_id"]

        # 2. Run all_sensors_missing -> real UNKNOWN + uncomputable comparator
        r_miss = c.post(f"/v2/command-center/sessions/{sid}/run", json={"scenario_id": "all_sensors_missing", "cycle_index": 0, "seed": 42}, headers=ha)
        assert r_miss.status_code == 200
        m_body = r_miss.json()
        assert m_body["run"]["summary"]["abstain"] is True
        assert m_body["forced_vs_selective"]["computable"] is False
        assert m_body["forced_vs_selective"]["not_computable_reason"] == "INSUFFICIENT_VALID_SENSORS"

        # 3. Rule-based local assistant references real evidence
        ans = c.post(f"/v2/command-center/sessions/{sid}/ask", json={"question": "Why UNKNOWN?"}, headers=hv)
        assert ans.status_code == 200
        ab = ans.json()
        assert ab["uses_external_llm"] is False and ab["has_sufficient_evidence"] is True
        assert "ALL_SENSORS_MISSING" in ab["decision_summary"]

        # 4. JSON & HTML reports verify digest and escape XSS
        rep_j = c.get(f"/v2/command-center/sessions/{sid}/report.json", headers=ha).json()
        assert verify_report_digest(rep_j) is True
        assert rep_j["actuation_enabled"] is False and rep_j["auto_work_order_created"] is False

        rep_h = c.get(f"/v2/command-center/sessions/{sid}/report.html", headers=ha)
        assert rep_h.status_code == 200 and "text/html" in rep_h.headers["content-type"]
        assert "<script>xss()</script>" not in rep_h.text and "&lt;script&gt;xss()&lt;/script&gt;" in rep_h.text

        # 5. Reset clears ONLY demo session runs; preserves historical diagnostic!
        rs = c.post(f"/v2/command-center/sessions/{sid}/reset", headers=ha)
        assert rs.status_code == 200 and rs.json()["historical_records_preserved"] is True
        assert repo.get_diagnostic("demo_org", diag_id) is not None
        assert len(c.get(f"/v2/command-center/sessions/{sid}", headers=ha).json()["runs"]) == 0
    finally:
        repo.close()


def test_demo_launcher_refuses_inherited_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MACHINASENSE_ENV", "local")
    monkeypatch.setenv("MACHINASENSE_SEED_DEMO", "1")
    monkeypatch.setenv("MACHINASENSE_DATABASE_URL", "postgresql://unused.invalid/unsafe")
    # No database connection or app construction should occur.
    with pytest.raises(RuntimeError, match="isolated SQLite"):
        create_platform_app_from_env()
