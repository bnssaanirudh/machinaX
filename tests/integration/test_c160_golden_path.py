"""C160 Integrated Golden-Path Qualification & C151-C159 Verification Suite.

Exercises the complete 15-step workflow against the real FastAPI v2 app + real verified
LocalModelRegistry bundle (cnn1d_uci447@1.1.0) + real held-out UCI 447 cycle (when available on
disk, otherwise explicitly flagged synthetic fixture), INCLUDING persistence across full app/DB
restart, server-side logout revocation, missing/corrupt UNKNOWN abstention, unsupported asset
refusal, cross-tenant 403, and C156 ProspectiveEarlyWarningMonitor bug regression.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_CLASS_MAP
from machinasense.features.preprocess import ChannelScaler
from machinasense.models.cnn1d import CompactCNN1D
from machinasense.prognostics.early_warning import ProspectiveEarlyWarningMonitor
from machinasense.schemas_v2 import TelemetryEnvelopeV2
from machinasense.serving.diagnostic_service import (
    DiagnosticService,
    LoadedModelState,
    ModelUnavailableError,
)
from machinasense.serving.platform_api import create_platform_app


def _make_app(db_path: Path):
    app = create_platform_app(
        db_path=db_path,
        environment="local",
        jwt_secret="c160-golden-path-jwt-secret-minimum-32-bytes!",
        seed_demo_tenant=False,
    )
    if not app.state.diagnostic_service.registry:
        # Clean CI checkout (gitignored best.pt absent): attach deterministic fixture CNN1D
        # explicitly tagged synthetic_fixture so the 15-step integration path runs end-to-end.
        import torch

        torch.manual_seed(42)
        mdl = CompactCNN1D(len(HYDRAULIC_CHANNEL_ORDER), HYDRAULIC_CLASS_MAP, hidden_dim=24)
        scaler = ChannelScaler(
            channel_order=HYDRAULIC_CHANNEL_ORDER,
            means={ch: 0.0 for ch in HYDRAULIC_CHANNEL_ORDER},
            stds={ch: 1.0 for ch in HYDRAULIC_CHANNEL_ORDER},
            fitted_on_ids_hash="0" * 64,
        )
        app.state.diagnostic_service.registry["ci_fixture_cnn1d@0.0.1"] = LoadedModelState(
            "ci_fixture_cnn1d@0.0.1",
            "ci_fixture_sha_only",
            mdl,
            scaler,
            target_len=60,
            acquisition_type="synthetic_fixture",
        )
    return app


def test_c160_full_15_step_golden_path_with_restart_persistence(tmp_path: Path) -> None:
    db_file = tmp_path / "golden_path.db"

    # Step 1: Start application (tenant A + tenant B isolated, real verified model bundle)
    app1 = _make_app(db_file)
    repo1 = app1.state.repo
    repo1.create_org("org_alpha", "Alpha Test Lab")
    repo1.create_org("org_beta", "Beta Test Lab")
    repo1.upsert_asset("org_alpha", "hyd_rig_01", "hydraulic_test_rig", "Hydraulic Rig 01")
    repo1.upsert_asset("org_alpha", "turbofan_01", "turbofan_engine", "Turbofan FD001 Sim")
    repo1.upsert_asset("org_beta", "hyd_rig_01", "hydraulic_test_rig", "Beta Rig 01")
    repo1.create_user("org_alpha", "op_alpha", "StrongOpPass!123", "operator")
    repo1.create_user("org_alpha", "vw_alpha", "StrongVwPass!123", "viewer")
    repo1.create_user("org_beta", "op_beta", "StrongBetaPass!1", "operator")

    c1 = TestClient(app1)
    # Step 15 (early invariant): actuation disabled
    h = c1.get("/health").json()
    assert h["actuation_enabled"] is False and h["advisory_only"] is True
    assert h["models_loaded"] >= 1, "Expected verified cnn1d_uci447@1.1.0 model loaded"

    # Step 2: Authenticate operator & viewer
    tok_op = c1.post("/v2/auth/login", json={"tenant_id": "org_alpha", "username": "op_alpha", "password": "StrongOpPass!123"}).json()["access_token"]
    tok_vw = c1.post("/v2/auth/login", json={"tenant_id": "org_alpha", "username": "vw_alpha", "password": "StrongVwPass!123"}).json()["access_token"]
    hdr_op = {"Authorization": f"Bearer {tok_op}"}
    hdr_vw = {"Authorization": f"Bearer {tok_vw}"}

    # Verify /v2/models exposes real verified bundle
    models = c1.get("/v2/models", headers=hdr_op).json()["models"]
    assert len(models) >= 1 and models[0]["verified"] is True

    # Step 3: Select existing asset via /v2/fleet/overview
    fleet = c1.get("/v2/fleet/overview", headers=hdr_op).json()["assets"]
    assert {a["asset_id"] for a in fleet} == {"hyd_rig_01", "turbofan_01"}

    # Step 4-7: Replay a valid recorded cycle -> real inference -> persist -> update asset status
    rep = c1.post("/v2/assets/hyd_rig_01/replay-recorded", json={"cycle_index": 0, "persist_telemetry": True}, headers=hdr_op)
    assert rep.status_code == 200, rep.text
    rj = rep.json()
    assert rj["status"] == "DIAGNOSED"
    assert rj["advisory_only"] is True and rj["actuation_enabled"] is False
    assert rj["telemetry_points_persisted"] > 0
    diag = rj["diagnostic"]
    did = diag["diagnostic_id"]
    rec = diag["record"]
    assert len(rec["record_digest"]) == 64
    assert rec["evidence"]["occlusion_computed"] is True

    # Real occlusion attribution endpoint (C157)
    attr = c1.get(f"/v2/diagnostics/{did}/attribution", headers=hdr_op)
    assert attr.status_code == 200
    att_obj = attr.json()["attribution"]
    assert att_obj["causal_claim"] is False and len(att_obj["sensors"]) == 17

    # Unsupported asset type must NOT fabricate a diagnosis (C152)
    unsup = c1.post("/v2/assets/turbofan_01/replay-recorded", json={"cycle_index": 0}, headers=hdr_op)
    assert unsup.status_code == 400

    # Insufficient window via /v2/telemetry/batch must return INSUFFICIENT_WINDOW (C152)
    batch_short = c1.post(
        "/v2/telemetry/batch",
        json={
            "envelopes": [
                TelemetryEnvelopeV2(
                    tenant_id="org_alpha", asset_id="hyd_rig_01", sensor_id="PS1", source_protocol="replay",
                    acquisition_type="synthetic_fixture", sequence=900001, device_time_s=1700000100.0,
                    ingest_time_s=1700000100.1, unit="bar", value=155.0,
                ).model_dump(mode="json")
            ],
            "run_inference": True,
        },
        headers=hdr_op,
    )
    assert batch_short.status_code == 200
    assert batch_short.json()["pipeline"]["status"] == "INSUFFICIENT_WINDOW"

    # Step 12-13: Inject all-missing corrupted observation -> mandatory UNKNOWN + advisory alert!
    corrupt = c1.post(
        "/v2/assets/hyd_rig_01/replay-recorded",
        json={"cycle_index": 0, "corrupt_mode": "all_missing", "persist_telemetry": False},
        headers=hdr_op,
    )
    assert corrupt.status_code == 200
    cj = corrupt.json()
    assert cj["asset_status"] == "UNKNOWN"
    assert cj["diagnostic"]["record"]["abstain"] is True
    assert all(v == "UNKNOWN" for v in cj["diagnostic"]["record"]["predicted_labels"].values())
    assert cj["alert_created"] is not None
    alert_id = cj["alert_created"]["alert_id"]

    # Viewer RBAC cannot acknowledge alerts or run replay (403)
    assert c1.patch(f"/v2/alerts/{alert_id}", json={"state": "ACKNOWLEDGED"}, headers=hdr_vw).status_code == 403
    assert c1.post("/v2/assets/hyd_rig_01/replay-recorded", json={"cycle_index": 0}, headers=hdr_vw).status_code == 403

    # Step 10: Operator acknowledges alert with review note + assignee
    ack = c1.patch(
        f"/v2/alerts/{alert_id}",
        json={"state": "ACKNOWLEDGED", "assignee": "op_alpha", "review_note": "Checked missing harness"},
        headers=hdr_op,
    )
    assert ack.status_code == 200 and ack.json()["state"] == "ACKNOWLEDGED"

    # Step 14: Cross-tenant access rejected with 403/404
    assert c1.get("/v2/assets?tenant_id=org_beta", headers=hdr_op).status_code == 403
    tok_beta = c1.post("/v2/auth/login", json={"tenant_id": "org_beta", "username": "op_beta", "password": "StrongBetaPass!1"}).json()["access_token"]
    hdr_beta = {"Authorization": f"Bearer {tok_beta}"}
    assert c1.get(f"/v2/diagnostics/{did}", headers=hdr_beta).status_code == 404
    assert c1.patch(f"/v2/alerts/{alert_id}", json={"state": "DISMISSED"}, headers=hdr_beta).status_code == 404

    # Logout revokes token server-side (C159)
    assert c1.post("/v2/auth/logout", headers=hdr_op).status_code == 200
    assert c1.get("/v2/assets", headers=hdr_op).status_code == 401

    repo1.close()

    # Step 11: Simulate full service restart (new FastAPI app + new SQLite connection)
    app2 = _make_app(db_file)
    c2 = TestClient(app2)
    tok_op2 = c2.post("/v2/auth/login", json={"tenant_id": "org_alpha", "username": "op_alpha", "password": "StrongOpPass!123"}).json()["access_token"]
    hdr_op2 = {"Authorization": f"Bearer {tok_op2}"}
    diags_after = c2.get("/v2/diagnostics?asset_id=hyd_rig_01", headers=hdr_op2).json()["diagnostics"]
    assert any(d["diagnostic_id"] == did for d in diags_after)
    from machinasense.schemas import PredictionRecord

    for d in diags_after:
        PredictionRecord.model_validate(d["record"])
    alerts_after = c2.get("/v2/alerts", headers=hdr_op2).json()["alerts"]
    persisted_al = next(a for a in alerts_after if a["alert_id"] == alert_id)
    assert persisted_al["state"] == "ACKNOWLEDGED" and persisted_al["review_note"] == "Checked missing harness"
    hist = c2.get(f"/v2/alerts/{alert_id}/history", headers=hdr_op2).json()["history"]
    assert len(hist) == 2 and hist[0]["new_state"] == "OPEN" and hist[1]["new_state"] == "ACKNOWLEDGED"
    app2.state.repo.close()


def test_c151_missing_model_fails_explicitly() -> None:
    svc = DiagnosticService({})
    with pytest.raises(ModelUnavailableError):
        svc.select_model()


def test_clean_checkout_missing_weights_boots_and_fails_closed(tmp_path: Path) -> None:
    """Simulates a clean GitHub clone: registry_state.json + bundle.json exist, best.pt absent."""
    import json
    import shutil

    reg_src = Path("artifacts/registry")
    if not (reg_src / "registry_state.json").is_file():
        pytest.skip("registry metadata absent")
    state = json.loads((reg_src / "registry_state.json").read_text(encoding="utf-8"))
    b_name = str(state["active"]).replace("@", "__")
    reg_dst = tmp_path / "registry"
    bdir_dst = reg_dst / "bundles" / b_name
    bdir_dst.mkdir(parents=True)
    shutil.copy2(reg_src / "registry_state.json", reg_dst / "registry_state.json")
    for src_f in (reg_src / "bundles" / b_name).iterdir():
        if src_f.is_file() and src_f.name != "best.pt":
            shutil.copy2(src_f, bdir_dst / src_f.name)
    assert not (bdir_dst / "best.pt").is_file()
    # Clean platform boot succeeds with empty registry if allow_unverified_empty=True
    svc = DiagnosticService.from_default_registry(reg_dst, allow_unverified_empty=True)
    if not Path("artifacts/runs/stage2_uci447_seed42/checkpoints/cnn1d_seed42/best.pt").is_file():
        assert svc.registry == {}
    # Tampered weight file MUST still raise CorruptBundleError (never swallowed!)
    (bdir_dst / "best.pt").write_bytes(b"tampered-bytes")
    from machinasense.storage.model_registry import CorruptBundleError

    with pytest.raises(CorruptBundleError, match="checksum mismatch"):
        DiagnosticService.from_default_registry(reg_dst, allow_unverified_empty=True)


def test_c156_early_warning_ignores_early_false_alarms_and_checks_monotonicity() -> None:
    """Proves early false alarm at RUL=250 does NOT count as true detection post-C156 fix."""
    mon = ProspectiveEarlyWarningMonitor(warning_horizon_cycles=30, baseline_cycles=10, threshold=0.6)
    # Create deterministic stub scores: alarm fires ONLY at cycles 5-6 (RUL=245..244 >> 60)
    mon._fitted = True
    rul = np.arange(250, 0, -1, dtype=np.float32)
    x = np.zeros((250, 2), dtype=np.float32)
    scores = np.zeros(250, dtype=np.float64)
    scores[5:7] = 0.9  # early false alarm well outside 2*30=60 cycle lead window!
    mon.score_engine = lambda _x: scores  # type: ignore[method-assign]
    res = mon.evaluate_engines([("eng_fa", x, rul)])
    assert res["detection_rate"] == 0.0, f"Early false alarm falsely counted as detection: {res}"
    assert res["lead_time_median_cycles"] is None
    assert res["false_alert_engine_rate"] == 1.0

    # Non-monotonic RUL violates chronology
    with pytest.raises(ValueError, match="Non-monotonic"):
        mon.evaluate_engines([("eng_bad", x[:4], np.array([10.0, 9.0, 12.0, 8.0]))])
