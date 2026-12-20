"""Repeatable end-to-end smoke check for the API serving cnn1d_uci447@1.1.0 (real UCI 447 + abstention cases).

Modes:
- Default (Compose): brings up ``docker compose up -d --wait``, checks both non-root containers,
  runs ``/health``, ``/ready``, ``/v1/models``, and ``/v1/diagnose`` (real UCI 447 test cycle if local
  raw cache exists, flatline synthetic, and all-missing), verifies sealed ``record_digest``, then tears down.
- ``--local-asgi``: executes the identical HTTP contract checks in-process against
  ``machinasense.serving.entrypoint:app`` via ``fastapi.testclient.TestClient`` (no Docker daemon needed).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

import numpy as np

from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_CHANNELS
from machinasense.schemas import PredictionRecord


def _verify_sealed_record(raw: dict[str, Any]) -> PredictionRecord:
    rec = PredictionRecord.model_validate(raw)
    assert rec.sealed().record_digest == rec.record_digest, "PredictionRecord seal digest mismatch!"
    return rec


def _build_real_uci_test_payload() -> dict[str, Any] | None:
    cache = Path("data/raw/uci_hydraulic_447/parsed_cache.npz")
    split_p = Path("artifacts/runs/stage1_uci447_seed42/split_manifest.json")
    if not cache.is_file() or not split_p.is_file():
        return None
    sm = json.loads(split_p.read_text(encoding="utf-8"))
    sample_id = sm["test_ids"][0]
    cycle_idx = int(sample_id.rsplit("_c", 1)[1])
    z = np.load(cache)
    channels: dict[str, list[float | None]] = {}
    masks: dict[str, list[bool]] = {}
    for ch in HYDRAULIC_CHANNEL_ORDER:
        arr = z[f"x_{ch}"][cycle_idx]
        msk = z[f"m_{ch}"][cycle_idx]
        channels[ch] = [None if not bool(m) else float(v) for v, m in zip(arr, msk, strict=True)]
        masks[ch] = [bool(m) for m in msk]
    return {
        "sample_id": f"smoke_real_{sample_id}",
        "work_unit_id": "wu_smoke_real",
        "dataset_id": "uci_hydraulic_447",
        "group_id": "smoke_test_split",
        "observed_until": 60.0,
        "channels": channels,
        "masks": masks,
        "sampling_rates": {ch: float(HYDRAULIC_CHANNELS[ch].sampling_rate_hz) for ch in HYDRAULIC_CHANNEL_ORDER},
        "units": {ch: HYDRAULIC_CHANNELS[ch].unit for ch in HYDRAULIC_CHANNEL_ORDER},
        "synthetic_or_demo": False,
    }


def _flatline_payload() -> dict[str, Any]:
    return {
        "sample_id": "smoke_flatline_1",
        "work_unit_id": "wu_smoke",
        "dataset_id": "uci_hydraulic_447",
        "group_id": "smoke",
        "observed_until": 60.0,
        "channels": {ch: [1.0] * 60 for ch in HYDRAULIC_CHANNEL_ORDER},
        "sampling_rates": {ch: float(HYDRAULIC_CHANNELS[ch].sampling_rate_hz) for ch in HYDRAULIC_CHANNEL_ORDER},
        "units": {ch: HYDRAULIC_CHANNELS[ch].unit for ch in HYDRAULIC_CHANNEL_ORDER},
        "synthetic_or_demo": True,
    }


def _all_missing_payload() -> dict[str, Any]:
    p = _flatline_payload()
    p["sample_id"] = "smoke_all_missing_1"
    p["channels"] = {ch: [None] * 60 for ch in HYDRAULIC_CHANNEL_ORDER}
    return p


def _assert_contract(get_fn: Any, post_fn: Any) -> dict[str, Any]:
    sh, h = get_fn("/health")
    assert sh == 200 and h["advisory_only"] is True and h["actuation_enabled"] is False, (sh, h)
    sr, rdy = get_fn("/ready")
    assert sr == 200 and "cnn1d_uci447@1.1.0" in rdy["models"], (sr, rdy)
    sm, mods = get_fn("/v1/models")
    assert sm == 200
    m0 = mods["models"][0]
    assert m0["model_id"] == "cnn1d_uci447@1.1.0", m0
    assert m0["calibration_version"] == "temp_scale_v1_1_reg", m0
    assert m0["acquisition_type"] == "real_lab_rig", m0

    sf, rf_raw = post_fn("/v1/diagnose", _flatline_payload())
    assert sf == 200
    rf = _verify_sealed_record(rf_raw)
    assert rf.abstain is True and all(v == "UNKNOWN" for v in rf.predicted_labels.values()), rf

    sa, ra_raw = post_fn("/v1/diagnose", _all_missing_payload())
    assert sa == 200
    ra = _verify_sealed_record(ra_raw)
    assert ra.abstain is True and ra.quality["all_missing"] is True
    assert "ALL_SENSORS_MISSING" in ra.reason_codes, ra.reason_codes
    assert all(v == "UNKNOWN" for v in ra.predicted_labels.values()), ra.predicted_labels

    real_info: dict[str, Any] = {"tested": False}
    real_payload = _build_real_uci_test_payload()
    if real_payload is not None:
        srl, rrl_raw = post_fn("/v1/diagnose", real_payload)
        assert srl == 200
        rrl = _verify_sealed_record(rrl_raw)
        assert rrl.model_id == "cnn1d_uci447@1.1.0"
        assert rrl.quality["all_missing"] is False
        assert rrl.quality["mean_valid_fraction"] > 0.99
        assert rrl.provenance["acquisition_type"] == "real_lab_rig"
        assert rrl.evidence["advisory_only"] is True and rrl.evidence["not_early_warning"] is True
        real_info = {
            "tested": True,
            "sample_id": rrl.sample_id,
            "abstain": rrl.abstain,
            "reason_codes": rrl.reason_codes,
            "predicted_labels": rrl.predicted_labels,
            "joint_min_confidence": round(float(rrl.quality["joint_min_confidence"]), 4),
            "record_digest_prefix": rrl.record_digest[:16],
        }

    return {
        "model_id": m0["model_id"],
        "calibration_version": m0["calibration_version"],
        "flatline_abstained": rf.abstain,
        "all_missing_abstained": ra.abstain,
        "real_uci447_cycle": real_info,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--local-asgi", action="store_true", help="Run in-process via TestClient without Docker.")
    args = ap.parse_args(argv)

    if args.local_asgi:
        from fastapi.testclient import TestClient

        from machinasense.serving.entrypoint import app

        client = TestClient(app)

        def get_fn(path: str) -> tuple[int, dict[str, Any]]:
            r = client.get(path)
            return r.status_code, r.json()

        def post_fn(path: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            r = client.post(path, json=payload)
            return r.status_code, r.json()

        summary = _assert_contract(get_fn, post_fn)
        summary["mode"] = "local_asgi"
        print(json.dumps(summary, indent=2))
        return 0

    up = subprocess.run(["docker", "compose", "up", "-d", "--wait", "--wait-timeout", "90"], capture_output=True, text=True)
    if up.returncode != 0:
        print(up.stdout, up.stderr, file=sys.stderr)
        subprocess.run(["docker", "compose", "down"], check=False)
        return 1
    try:
        uid_api = subprocess.check_output(["docker", "compose", "exec", "-T", "api", "id", "-u"], text=True).strip()
        uid_dash = subprocess.check_output(["docker", "compose", "exec", "-T", "dashboard", "id", "-u"], text=True).strip()
        assert uid_api == "10001" and uid_dash == "10001", (uid_api, uid_dash)

        def http_get(path: str) -> tuple[int, dict[str, Any]]:
            with urllib.request.urlopen(f"http://127.0.0.1:8000{path}", timeout=10) as r:
                return int(r.status), json.loads(r.read().decode("utf-8"))

        def http_post(path: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                f"http://127.0.0.1:8000{path}", data=data, headers={"Content-Type": "application/json"}, method="POST"
            )
            with urllib.request.urlopen(req, timeout=20) as r:
                return int(r.status), json.loads(r.read().decode("utf-8"))

        summary = _assert_contract(http_get, http_post)
        dash_code = urllib.request.urlopen("http://127.0.0.1:8501/_stcore/health", timeout=10).status
        assert dash_code == 200
        summary["mode"] = "docker_compose"
        summary["non_root_uids"] = {"api": uid_api, "dashboard": uid_dash}
        summary["dashboard_health"] = dash_code
        print(json.dumps(summary, indent=2))
        return 0
    finally:
        subprocess.run(["docker", "compose", "down"], check=False)


if __name__ == "__main__":
    raise SystemExit(main())
