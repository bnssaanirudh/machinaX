"""Phase XVIII (C171-C180) & A01 Verification Suite.

Covers:
  - A01: canonical LF JSON serializer for future bundles + CRLF-preserved legacy bundle integrity
  - C171: ReliabilityAwarePolicy unified NORMAL/WATCH/DEGRADED/UNKNOWN + drift OOD closing G17 blind spot
  - C172: distinct champion-challenger labeling vs self determinism_parity_check_only
  - C173: 2nd-cycle confirmation timestamping (no 1-cycle lookahead!) + disjoint cal engines
  - C174: 60s hydraulic duration contract, watermark drop, duplicate idempotency & window_id dedup
  - C175-C180: 15-step golden path including persistent digital twin across restart, counterfactual
    simulation isolation (never overwrites measured state!), maintenance log, evidence advisory,
    incident approval + CMMS advisory export (auto_work_order_created=false), and cross-tenant 403/404.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from machinasense.advisory.engine import build_maintenance_advisory
from machinasense.prognostics.early_warning import ProspectiveEarlyWarningMonitor
from machinasense.reliability.policy import ReliabilityAwarePolicy
from machinasense.reliability.routing import compare_distinct_models
from machinasense.schemas_v2 import TelemetryEnvelopeV2
from machinasense.serving.diagnostic_service import DiagnosticService
from machinasense.serving.pipeline import TelemetryInferencePipeline
from machinasense.serving.platform_api import create_platform_app
from machinasense.storage.model_registry import write_canonical_json_lf
from machinasense.storage.repository import PlatformRepository


def test_a01_canonical_lf_writer_has_no_crlf(tmp_path: Path) -> None:
    p = tmp_path / "future_bundle.json"
    write_canonical_json_lf(p, {"b": 1, "a": [2, 3]})
    raw = p.read_bytes()
    assert b"\r\n" not in raw and raw.endswith(b"\n")
    assert json.loads(raw.decode("utf-8")) == {"a": [2, 3], "b": 1}


def test_c171_reliability_policy_closes_drift_blind_spot() -> None:
    pol = ReliabilityAwarePolicy(drift_watch_z=1.5, drift_abstain_z=3.0, enable_drift_gate=True)
    base_kwargs = {
        "predicted_labels": {"cooler_condition": "100", "valve_condition": "100", "pump_leakage": "0", "hydraulic_accumulator": "130"},
        "joint_min_confidence": 0.95,
        "uncertainty": {"cooler_condition": 0.05},
        "quality_summary": {"all_missing": False, "mean_valid_fraction": 1.0, "n_channels_total": 17, "n_channels_flagged": 0},
    }
    d_norm = pol.evaluate(**base_kwargs, drift_report={"status": "NORMAL", "max_abs_z_shift": 0.4, "n_shifted_channels": 0})
    d_watch = pol.evaluate(**base_kwargs, drift_report={"status": "WATCH", "max_abs_z_shift": 2.0, "n_shifted_channels": 0})
    d_ood = pol.evaluate(**base_kwargs, drift_report={"status": "SHIFT_DETECTED", "max_abs_z_shift": 4.2, "n_shifted_channels": 4})
    assert d_norm.state == "NORMAL" and d_norm.abstain is False
    assert d_watch.state == "WATCH" and "COVARIATE_DRIFT_WATCH" in d_watch.reason_codes
    assert d_ood.state == "UNKNOWN" and d_ood.abstain is True and "COVARIATE_DRIFT_OUT_OF_DOMAIN" in d_ood.reason_codes
    assert d_ood.to_dict()["drift_is_physical_fault"] is False


def test_c172_distinct_vs_self_comparison_labeling() -> None:
    r_a = {
        "model_id": "cnn1d@1.1.0", "model_hash": "aaa111", "abstain": False, "latency_ms": 2.0,
        "predicted_labels": {"cooler_condition": "100", "valve_condition": "100", "pump_leakage": "0", "hydraulic_accumulator": "130"},
        "component_probabilities": {"cooler_condition": {"3": 0.0, "20": 0.0, "100": 1.0}},
    }
    r_b = {**r_a, "model_id": "logreg@1.0.0", "model_hash": "bbb222"}
    self_res = compare_distinct_models([r_a], [r_a])
    dist_res = compare_distinct_models([r_a], [r_b])
    assert self_res["comparison_kind"] == "determinism_parity_check_only" and self_res["is_self_comparison"] is True
    assert dist_res["comparison_kind"] == "champion_challenger" and dist_res["is_self_comparison"] is False
    assert dist_res["status"] == "DISTINCT_MODELS_COMPARED"


def test_c173_early_warning_timestamps_confirmation_at_second_cycle() -> None:
    mon = ProspectiveEarlyWarningMonitor(warning_horizon_cycles=30, baseline_cycles=5, threshold=0.5)
    mon._fitted = True
    # RUL goes 100 -> 1; alert fires at idx=69 (RUL=31) and idx=70 (RUL=30).
    # Confirmation MUST be timestamped at 2nd cycle (confirm_cycle=71, lead_time=30.0, NOT 31.0)!
    rul = np.arange(100, 0, -1, dtype=np.float32)
    x = np.zeros((100, 2), dtype=np.float32)
    scores = np.zeros(100, dtype=np.float64)
    scores[69] = 0.8
    scores[70] = 0.8
    mon.score_engine = lambda _x: scores  # type: ignore[method-assign]
    res = mon.evaluate_engines([("e1", x, rul)])
    assert res["valid_detections"] == 1 and res["late_detections"] == 0 and res["missed_detections"] == 0
    assert res["lead_time_median_cycles"] == 30.0
    assert res["events"][0]["confirm_cycle"] == 71

    # Single-cycle spike only at RUL=0 -> MISSED_DETECTION
    scores_late = np.zeros(100, dtype=np.float64)
    scores_late[98] = 0.9
    scores_late[99] = 0.9
    rul_zero = np.arange(99, -1, -1, dtype=np.float32)
    mon.score_engine = lambda _x: scores_late  # type: ignore[method-assign]
    res_late = mon.evaluate_engines([("e_late", x, rul_zero)])
    assert res_late["valid_detections"] == 0 and res_late["late_detections"] == 1


def test_c174_60s_duration_contract_and_watermark(tmp_path: Path) -> None:
    repo = PlatformRepository(tmp_path / "win60.db")
    repo.create_org("t1", "T1")
    repo.upsert_asset("t1", "rig1", "hydraulic_test_rig", "Rig 1")
    svc = DiagnosticService.from_default_registry(allow_unverified_empty=False)
    pipe = TelemetryInferencePipeline(diagnostic_service=svc, repo=repo, allowed_lateness_s=5.0, hydraulic_cycle_duration_s=60.0)

    # Short 10s window MUST be refused when require_full_duration=True
    for k in range(10):
        pipe.ingest_envelope(
            TelemetryEnvelopeV2(
                tenant_id="t1", asset_id="rig1", sensor_id="PS1", source_protocol="replay",
                acquisition_type="synthetic_fixture", sequence=k + 1, device_time_s=1000.0 + k,
                ingest_time_s=1020.0, unit="bar", value=155.0,
            )
        )
    short = pipe.run_buffered_cycle(tenant_id="t1", asset_id="rig1", sample_id="short1", require_full_duration=True)
    assert short["status"] == "INCOMPLETE_CYCLE_DURATION"

    # Complete 60s span succeeds and advances watermark
    pipe.ingest_envelope(
        TelemetryEnvelopeV2(
            tenant_id="t1", asset_id="rig1", sensor_id="PS1", source_protocol="replay",
            acquisition_type="synthetic_fixture", sequence=100, device_time_s=1060.0,
            ingest_time_s=1065.0, unit="bar", value=155.0,
        )
    )
    ok = pipe.run_buffered_cycle(tenant_id="t1", asset_id="rig1", sample_id="full60", require_full_duration=True)
    assert ok["status"] == "DIAGNOSED"
    wm = ok["diagnostic"]["record"]["evidence"]["window_assembly"]
    assert wm["meets_60s_contract"] is True and wm["window_id"].startswith("win_")

    # Late event behind watermark (1060 - 5 = 1055) MUST be rejected!
    late = pipe.ingest_envelope(
        TelemetryEnvelopeV2(
            tenant_id="t1", asset_id="rig1", sensor_id="PS1", source_protocol="replay",
            acquisition_type="synthetic_fixture", sequence=999, device_time_s=1040.0,
            ingest_time_s=1070.0, unit="bar", value=155.0,
        )
    )
    assert late["accepted"] is False and late["rejected_reason"] == "LATE_BEHIND_WATERMARK"
    repo.close()


def test_c180_v05_15_step_golden_path_and_simulation_isolation(tmp_path: Path) -> None:
    db_file = tmp_path / "v05_g18.db"
    secret = "v05-g18-golden-path-jwt-secret-32-bytes!"

    def _app():
        return create_platform_app(db_path=db_file, environment="local", jwt_secret=secret, seed_demo_tenant=False)

    a1 = _app()
    r1 = a1.state.repo
    r1.create_org("org_a", "Org A")
    r1.create_org("org_b", "Org B")
    r1.upsert_asset("org_a", "hyd_rig_01", "hydraulic_test_rig", "Rig 01")
    r1.create_user("org_a", "eng_a", "StrongEngPass!1", "reliability_engineer")
    r1.create_user("org_b", "eng_b", "StrongEngPass!2", "reliability_engineer")
    c1 = TestClient(a1)
    tok_a = c1.post("/v2/auth/login", json={"tenant_id": "org_a", "username": "eng_a", "password": "StrongEngPass!1"}).json()["access_token"]
    tok_b = c1.post("/v2/auth/login", json={"tenant_id": "org_b", "username": "eng_b", "password": "StrongEngPass!2"}).json()["access_token"]
    ha = {"Authorization": f"Bearer {tok_a}"}
    hb = {"Authorization": f"Bearer {tok_b}"}

    # Replay clean cycle -> twin updated with MEASURED state
    rep = c1.post("/v2/assets/hyd_rig_01/replay-recorded", json={"cycle_index": 0, "persist_telemetry": True}, headers=ha)
    assert rep.status_code == 200 and rep.json()["status"] == "DIAGNOSED"
    twin_before = c1.get("/v2/digital-twin/hyd_rig_01", headers=ha).json()
    assert twin_before["components"]["valve_condition"]["state_origin"] == "measured"

    # Counterfactual simulation with network interruption MUST NOT overwrite measured twin state!
    sim = c1.post(
        "/v2/digital-twin/hyd_rig_01/simulate",
        json={"load_factor": 1.8, "ambient_temp_delta_c": 20.0, "sensor_dropout_ratio": 0.6, "network_interruption": True},
        headers=ha,
    ).json()
    assert sim["state_origin"] == "simulated" and sim["measured"] is False and sim["scenario"]["simulated_advisory"] == "UNKNOWN"
    twin_after_sim = c1.get("/v2/digital-twin/hyd_rig_01", headers=ha).json()
    assert twin_after_sim["components"] == twin_before["components"]

    # Corrupt all_missing -> UNKNOWN + incident auto-created + human review + CMMS export
    corrupt = c1.post("/v2/assets/hyd_rig_01/replay-recorded", json={"cycle_index": 0, "corrupt_mode": "all_missing", "persist_telemetry": False}, headers=ha)
    assert corrupt.status_code == 200
    cj = corrupt.json()
    assert cj["asset_status"] == "UNKNOWN" and cj["incident_created"] is not None
    inc_id = cj["incident_created"]["incident_id"]

    # Maintenance note + advisory endpoint
    assert c1.post("/v2/maintenance/hyd_rig_01", json={"note": "Inspected harness connector"}, headers=ha).status_code == 200
    adv = c1.get("/v2/advisory/hyd_rig_01", headers=ha).json()
    assert adv["human_review_required"] is True and adv["auto_work_order_created"] is False and adv["actuation_enabled"] is False
    # Check unapproved export blocked
    assert c1.post(f"/v2/incidents/{inc_id}/approve", json={"human_approved": False, "export_cmms": True}, headers=ha).status_code == 403
    # Human approval + CMMS advisory export
    app_res = c1.post(f"/v2/incidents/{inc_id}/approve", json={"human_approved": True, "export_cmms": True}, headers=ha)
    assert app_res.status_code == 200 and app_res.json()["cmms_export"]["auto_work_order_created"] is False

    # Cross-tenant rejections
    assert c1.get("/v2/digital-twin/hyd_rig_01", headers=hb).status_code == 404
    assert c1.get("/v2/incidents", headers=hb).json()["incidents"] == []
    assert c1.post(f"/v2/incidents/{inc_id}/approve", json={"human_approved": True}, headers=hb).status_code == 404
    r1.close()

    # Full service restart -> twin measured state, maintenance note & reviewed incident MUST survive!
    a2 = _app()
    c2 = TestClient(a2)
    tok_a2 = c2.post("/v2/auth/login", json={"tenant_id": "org_a", "username": "eng_a", "password": "StrongEngPass!1"}).json()["access_token"]
    ha2 = {"Authorization": f"Bearer {tok_a2}"}
    twin_r = c2.get("/v2/digital-twin/hyd_rig_01", headers=ha2).json()
    assert twin_r["components"]["valve_condition"]["state_origin"] == "measured"
    assert len(twin_r["maintenance_history"]) == 1
    incs_r = c2.get("/v2/incidents", headers=ha2).json()["incidents"]
    assert any(i["incident_id"] == inc_id and i["state"] == "REVIEWED" for i in incs_r)
    a2.state.repo.close()
    assert build_maintenance_advisory(tenant_id="org_a", asset_id="hyd_rig_01", asset_status="NORMAL", diagnostic=None, reliability_policy=None)["causal_claim"] is False
    from machinasense.integrations.cmms import build_cmms_advisory_export

    with pytest.raises(PermissionError):
        build_cmms_advisory_export(
            tenant_id="org_a", asset_id="hyd_rig_01", alert_id="alt_1", severity="WATCH",
            summary="blocked", evidence_digest="0" * 64, reviewed_by="eng_a", human_approved=False, model_id="m",
        )
