"""Phase XVII (C161-C170) Advanced Reliability Lab unit & integration tests."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER
from machinasense.features.preprocess import ChannelScaler
from machinasense.reliability.drift import compute_channel_drift
from machinasense.reliability.fault_lab import (
    FaultInjectionSpec,
    apply_fault_injection,
    compute_risk_coverage_metrics,
)
from machinasense.reliability.shadow import compare_shadow_predictions
from machinasense.serving.platform_api import create_platform_app


def _make_app(db_path: Path):
    return create_platform_app(
        db_path=db_path,
        environment="local",
        jwt_secret="c161-c170-reliability-lab-jwt-secret-32b!",
        seed_demo_tenant=False,
    )


def test_c161_jwt_revocation_and_governance_survive_full_restart(tmp_path: Path) -> None:
    db_file = tmp_path / "rel_restart.db"
    app1 = _make_app(db_file)
    r1 = app1.state.repo
    r1.create_org("org_a", "Org A")
    r1.create_user("org_a", "admin_a", "StrongPass!123", "org_admin")
    app1.state.governance.register_candidate("cand@1.0", "a" * 64, {"macro_f1": 0.81})
    app1.state.governance.mark_validated("cand@1.0", reviewer="admin_a", notes="validated")
    app1.state.governance.approve_for_promotion("cand@1.0", approver="admin_a", role="org_admin")

    c1 = TestClient(app1)
    tok = c1.post("/v2/auth/login", json={"tenant_id": "org_a", "username": "admin_a", "password": "StrongPass!123"}).json()["access_token"]
    assert c1.get("/v2/assets", headers={"Authorization": f"Bearer {tok}"}).status_code == 200
    assert c1.post("/v2/auth/logout", headers={"Authorization": f"Bearer {tok}"}).status_code == 200
    assert c1.get("/v2/assets", headers={"Authorization": f"Bearer {tok}"}).status_code == 401
    r1.close()

    # Restart app on SAME SQLite DB -> revoked JWT MUST stay 401 and governance MUST keep state!
    app2 = _make_app(db_file)
    c2 = TestClient(app2)
    assert c2.get("/v2/assets", headers={"Authorization": f"Bearer {tok}"}).status_code == 401
    tok2 = c2.post("/v2/auth/login", json={"tenant_id": "org_a", "username": "admin_a", "password": "StrongPass!123"}).json()["access_token"]
    gov_list = c2.get("/v2/governance/models", headers={"Authorization": f"Bearer {tok2}"}).json()["models"]
    cand = next(m for m in gov_list if m["model_id"] == "cand@1.0")
    assert cand["state"] == "APPROVED_FOR_PROMOTION" and len(cand["approvals"]) == 1
    app2.state.repo.close()


def test_c161_seeded_demo_restart_is_idempotent(tmp_path: Path) -> None:
    """Re-booting create_platform_app(seed_demo_tenant=True) on same DB must NOT crash on ACTIVE model."""
    db_file = tmp_path / "seeded_restart.db"
    a1 = create_platform_app(db_path=db_file, environment="local", jwt_secret="c161-seeded-restart-jwt-secret-32b!", seed_demo_tenant=True, demo_admin_password="DemoSeedPass!1")
    a1.state.repo.close()
    a2 = create_platform_app(db_path=db_file, environment="local", jwt_secret="c161-seeded-restart-jwt-secret-32b!", seed_demo_tenant=True, demo_admin_password="DemoSeedPass!1")
    recs = {r["model_id"]: r["state"] for r in a2.state.governance.list_records()}
    assert recs["cnn1d_uci447@1.1.0"] == "ACTIVE"
    a2.state.repo.close()


def test_c162_c163_fault_injection_determinism_and_risk_coverage() -> None:
    channels: dict[str, list[float | None]] = {ch: [float(i) for i in range(20)] for ch in HYDRAULIC_CHANNEL_ORDER}
    masks = {ch: [True] * 20 for ch in HYDRAULIC_CHANNEL_ORDER}

    c1, m1, meta1 = apply_fault_injection(channels, masks, FaultInjectionSpec(mode="gaussian_noise", severity=0.5, seed=99))
    c2, m2, meta2 = apply_fault_injection(channels, masks, FaultInjectionSpec(mode="gaussian_noise", severity=0.5, seed=99))
    assert c1 == c2 and m1 == m2 and meta1 == meta2 and meta1["synthetic_perturbation"] is True

    ca, ma, _ = apply_fault_injection(channels, masks, FaultInjectionSpec(mode="all_missing", severity=1.0, seed=1))
    assert all(v is None for ch in HYDRAULIC_CHANNEL_ORDER for v in ca[ch])
    assert all(not mv for ch in HYDRAULIC_CHANNEL_ORDER for mv in ma[ch])

    # Abstentions must NEVER count as correct in AURC / accepted_exact_acc
    recs = [
        {
            "abstain": False,
            "quality": {"joint_min_confidence": 0.9, "mean_valid_fraction": 1.0},
            "component_probabilities": {"cooler_condition": {"3": 0.05, "20": 0.05, "100": 0.9}},
        },
        {
            "abstain": True,
            "quality": {"joint_min_confidence": 0.2, "mean_valid_fraction": 0.0},
            "component_probabilities": {"cooler_condition": {"3": 0.8, "20": 0.1, "100": 0.1}},
        },
    ]
    targets = [{"cooler_condition": "100"}, {"cooler_condition": "100"}]
    rc = compute_risk_coverage_metrics(recs, targets=targets)
    assert rc["coverage"] == 0.5 and rc["abstention_rate"] == 0.5
    assert rc["accepted_exact_acc"] == 1.0
    assert rc["aurc"] is not None and rc["aurc"] > 0.0  # abstained error stays in full curve


def test_c164_c165_drift_and_shadow_parity() -> None:
    scaler = ChannelScaler(
        channel_order=("PS1",),
        means={"PS1": 150.0},
        stds={"PS1": 5.0},
        fitted_on_ids_hash="0" * 64,
    )
    clean_pts = [{"sensor_id": "PS1", "value": 150.0 + (i % 3 - 1)} for i in range(20)]
    shifted_pts = [{"sensor_id": "PS1", "value": 180.0 + (i % 3)} for i in range(20)]
    assert compute_channel_drift(clean_pts, scaler)["status"] == "NORMAL"
    d_shift = compute_channel_drift(shifted_pts, scaler)
    assert d_shift["status"] == "SHIFT_DETECTED" and d_shift["max_abs_z_shift"] >= 5.0

    rec_a = {
        "model_id": "m1", "abstain": False, "latency_ms": 1.2,
        "predicted_labels": {"cooler_condition": "100", "valve_condition": "100", "pump_leakage": "0", "hydraulic_accumulator": "130"},
        "component_probabilities": {"cooler_condition": {"3": 0.0, "20": 0.0, "100": 1.0}},
    }
    rec_b = {**rec_a, "model_id": "m2", "abstain": True, "component_probabilities": {"cooler_condition": {"3": 0.5, "20": 0.0, "100": 0.5}}}
    assert compare_shadow_predictions([rec_a], [rec_a])["status"] == "PARITY_OK"
    assert compare_shadow_predictions([rec_a], [rec_b])["status"] == "DIVERGENCE_DETECTED"


def test_c166_c167_reliability_api_feedback_isolation_and_rbac(tmp_path: Path) -> None:
    app = _make_app(tmp_path / "rel_api.db")
    repo = app.state.repo
    repo.create_org("org_a", "Org A")
    repo.create_org("org_b", "Org B")
    repo.upsert_asset("org_a", "hyd_rig_01", "hydraulic_test_rig", "Rig A")
    repo.create_user("org_a", "op_a", "StrongOpPass!1", "operator")
    repo.create_user("org_a", "vw_a", "StrongVwPass!1", "viewer")
    repo.create_user("org_b", "op_b", "StrongOpPass!2", "operator")

    c = TestClient(app)
    tok_op = c.post("/v2/auth/login", json={"tenant_id": "org_a", "username": "op_a", "password": "StrongOpPass!1"}).json()["access_token"]
    tok_vw = c.post("/v2/auth/login", json={"tenant_id": "org_a", "username": "vw_a", "password": "StrongVwPass!1"}).json()["access_token"]
    tok_b = c.post("/v2/auth/login", json={"tenant_id": "org_b", "username": "op_b", "password": "StrongOpPass!2"}).json()["access_token"]
    h_op = {"Authorization": f"Bearer {tok_op}"}
    h_vw = {"Authorization": f"Bearer {tok_vw}"}
    h_b = {"Authorization": f"Bearer {tok_b}"}

    # Replay cycle -> submit operator feedback -> verify RBAC & tenant isolation
    rep = c.post("/v2/assets/hyd_rig_01/replay-recorded", json={"cycle_index": 0, "persist_telemetry": True}, headers=h_op)
    assert rep.status_code == 200
    did = rep.json()["diagnostic"]["diagnostic_id"]
    assert c.post(f"/v2/diagnostics/{did}/feedback", json={"verdict": "CONFIRMED", "note": "vw blocked"}, headers=h_vw).status_code == 403
    fb = c.post(f"/v2/diagnostics/{did}/feedback", json={"verdict": "CONFIRMED", "note": "Verified on rig"}, headers=h_op)
    assert fb.status_code == 200 and fb.json()["mutates_frozen_evidence"] is False
    assert c.get(f"/v2/diagnostics/{did}/feedback", headers=h_b).status_code == 404
    assert len(c.get(f"/v2/diagnostics/{did}/feedback", headers=h_op).json()["feedback"]) == 1

    # Drift endpoint
    dr = c.get("/v2/reliability/drift/hyd_rig_01", headers=h_op)
    assert dr.status_code == 200 and "status" in dr.json()

    # Reliability sweep endpoint
    assert c.post("/v2/reliability/experiments", json={"n_cycles": 2}, headers=h_vw).status_code == 403
    exp = c.post(
        "/v2/reliability/experiments",
        json={"asset_id": "hyd_rig_01", "n_cycles": 2, "seed": 42, "modes": [{"mode": "clean", "severity": 0.0}, {"mode": "all_missing", "severity": 1.0}]},
        headers=h_op,
    )
    assert exp.status_code == 200, exp.text
    ej = exp.json()
    assert ej["summary"]["modes"][1]["all_unknown"] is True
    assert c.get(f"/v2/reliability/experiments/{ej['run_id']}", headers=h_b).status_code == 404
    assert c.get(f"/v2/reliability/experiments/{ej['run_id']}", headers=h_op).status_code == 200

    # Shadow compare endpoint
    sh = c.post("/v2/reliability/shadow-compare", json={"n_cycles": 2}, headers=h_op)
    assert sh.status_code == 200 and sh.json()["status"] == "PARITY_OK"
    repo.close()
