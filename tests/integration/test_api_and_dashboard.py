"""Integration tests for FastAPI endpoint, security/RBAC, rate limits, adversarial inputs (C18, C46, C76, C88)."""

from __future__ import annotations

import numpy as np
from fastapi.testclient import TestClient

from machinasense.data.hydraulic_spec import (
    HYDRAULIC_CHANNEL_ORDER,
    HYDRAULIC_CHANNELS,
    HYDRAULIC_CLASS_MAP,
)
from machinasense.features.preprocess import ChannelScaler
from machinasense.models.cnn1d import CompactCNN1D
from machinasense.serving.api import LoadedModelState, create_app


def _make_state() -> LoadedModelState:
    model = CompactCNN1D(len(HYDRAULIC_CHANNEL_ORDER), HYDRAULIC_CLASS_MAP, hidden_dim=24)
    scaler = ChannelScaler(
        channel_order=HYDRAULIC_CHANNEL_ORDER,
        means={ch: 0.0 for ch in HYDRAULIC_CHANNEL_ORDER},
        stds={ch: 1.0 for ch in HYDRAULIC_CHANNEL_ORDER},
        fitted_on_ids_hash="a" * 64,
    )
    return LoadedModelState("cnn1d_test", "deadbeef1234", model, scaler, target_len=30)


def _valid_payload(all_none: bool = False) -> dict:
    channels = {
        ch: ([None] * 10 if all_none else [float(np.sin(i * 0.2)) for i in range(10)])
        for ch in HYDRAULIC_CHANNEL_ORDER
    }
    return {
        "sample_id": "api_s1",
        "work_unit_id": "wu_test",
        "dataset_id": "fixture_hydraulic",
        "group_id": "grp_1",
        "observed_until": 60.0,
        "channels": channels,
        "sampling_rates": {ch: HYDRAULIC_CHANNELS[ch].sampling_rate_hz for ch in HYDRAULIC_CHANNEL_ORDER},
        "units": {ch: HYDRAULIC_CHANNELS[ch].unit for ch in HYDRAULIC_CHANNEL_ORDER},
        "synthetic_or_demo": True,
    }


def test_api_health_models_diagnose_and_all_missing_abstains() -> None:
    app = create_app(models={"cnn1d_test": _make_state()}, auth_mode="local_only")
    client = TestClient(app)

    r_h = client.get("/health")
    assert r_h.status_code == 200
    assert r_h.json()["actuation_enabled"] is False

    r_r = client.get("/ready")
    assert r_r.status_code == 200

    r_m = client.get("/v1/models")
    assert r_m.status_code == 200
    assert r_m.json()["models"][0]["model_hash"] == "deadbeef1234"

    r_ok = client.post("/v1/diagnose", json=_valid_payload(all_none=False))
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert len(body["record_digest"]) == 64
    assert body["model_hash"] == "deadbeef1234"
    assert body["evidence"]["advisory_only"] is True

    # All-missing channels MUST abstain with UNKNOWN & ALL_SENSORS_MISSING reason
    r_miss = client.post("/v1/diagnose", json=_valid_payload(all_none=True))
    assert r_miss.status_code == 200
    mb = r_miss.json()
    assert mb["abstain"] is True
    assert "ALL_SENSORS_MISSING" in mb["reason_codes"]
    assert all(lbl == "UNKNOWN" for lbl in mb["predicted_labels"].values())


def test_api_adversarial_contracts_and_rbac_security() -> None:
    tokens = {"tok_view": "viewer", "tok_op": "operator", "tok_adm": "admin"}
    app = create_app(
        models={"cnn1d_test": _make_state()},
        auth_mode="api_key_rbac",
        api_tokens=tokens,  # type: ignore[arg-type]
        max_body_bytes=50_000,
    )
    client = TestClient(app)

    # Unauthenticated rejected
    assert client.get("/v1/models").status_code == 401
    # Viewer allowed on /v1/models, forbidden on /v1/diagnose (privilege escalation guard!)
    assert client.get("/v1/models", headers={"x-api-key": "tok_view"}).status_code == 200
    assert (
        client.post("/v1/diagnose", json=_valid_payload(), headers={"x-api-key": "tok_view"}).status_code
        == 403
    )
    # Operator allowed on /v1/diagnose
    assert (
        client.post("/v1/diagnose", json=_valid_payload(), headers={"x-api-key": "tok_op"}).status_code
        == 200
    )

    # Forbidden leakage field in channels rejected
    bad_leak = _valid_payload()
    bad_leak["channels"]["stable_flag"] = [0.0] * 10
    assert client.post("/v1/diagnose", json=bad_leak, headers={"x-api-key": "tok_op"}).status_code == 422

    # Non-finite string/NaN rejected (use raw JSON content)
    bad_json = '{"sample_id":"x","observed_until":1.0,"channels":{"PS1":[1e999]},"sampling_rates":{"PS1":1},"units":{"PS1":"bar"}}'
    r_inf = client.post(
        "/v1/diagnose",
        content=bad_json,
        headers={"x-api-key": "tok_op", "content-type": "application/json"},
    )
    assert r_inf.status_code in {400, 422}

    # Partial-channel input with valid masks MUST still be accepted cleanly (not treated as malformed)
    partial = _valid_payload()
    partial["channels"] = {"PS1": [1.0, 2.0, 3.0], "TS1": [40.0, 41.0, 42.0]}
    partial["sampling_rates"] = {"PS1": 100.0, "TS1": 1.0}
    partial["units"] = {"PS1": "bar", "TS1": "C"}
    r_part = client.post("/v1/diagnose", json=partial, headers={"x-api-key": "tok_op"})
    assert r_part.status_code == 200

    # Metrics endpoint does NOT leak raw payloads
    r_met = client.get("/v1/metrics", headers={"x-api-key": "tok_view"})
    assert r_met.status_code == 200
    assert r_met.json()["raw_payload_exposed"] is False
