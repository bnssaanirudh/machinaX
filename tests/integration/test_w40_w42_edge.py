"""W40/W42 tests: ONNX artifact parity check + offline-first edge reconnect, restart & dedup."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from machinasense.edge.offline_agent import OfflineEdgeAgent
from machinasense.schemas_v2 import TelemetryEnvelopeV2


def test_w40_onnx_fp32_artifact_parity_if_present() -> None:
    onnx_p = Path("artifacts/export/cnn1d_uci447_fp32.onnx")
    if not onnx_p.is_file():
        pytest.skip("ONNX binary is gitignored and absent in fresh clone")
    import onnx
    import onnxruntime as ort

    onnx.checker.check_model(onnx.load(str(onnx_p)))
    so = ort.SessionOptions()
    so.intra_op_num_threads = 1
    sess = ort.InferenceSession(str(onnx_p), so, providers=["CPUExecutionProvider"])
    # All-missing input MUST produce finite logits deterministically
    x_zero = np.zeros((2, 17, 120), dtype=np.float32)
    m_zero = np.zeros((2, 17, 120), dtype=bool)
    out1 = sess.run(None, {"x": x_zero, "mask": m_zero})
    out2 = sess.run(None, {"x": x_zero, "mask": m_zero})
    for a, b in zip(out1, out2, strict=True):
        assert np.all(np.isfinite(a))
        assert np.allclose(a, b, atol=0.0)


def test_w42_offline_edge_restart_and_intermittent_sync(tmp_path: Path) -> None:
    db = tmp_path / "edge_persist.db"
    agent = OfflineEdgeAgent(db, asset_id="edge_a1", tenant_id="t1")
    for seq in range(1, 6):
        env = TelemetryEnvelopeV2(
            tenant_id="t1", asset_id="edge_a1", sensor_id="PS1", source_protocol="mqtt",
            acquisition_type="simulated_mqtt", sequence=seq, device_time_s=float(seq * 10),
            ingest_time_s=float(seq * 10 + 0.1), unit="bar", value=160.0 + seq,
        )
        assert agent.buffer_telemetry(env) is True
        assert agent.buffer_telemetry(env) is False  # idempotent dedup
    agent.close()

    # Simulate process restart -> queue MUST survive intact
    agent2 = OfflineEdgeAgent(db, asset_id="edge_a1", tenant_id="t1")
    assert agent2.pending_count() == 5

    # Intermittent connectivity: first 2 succeed, 3rd fails, remaining succeed on retry
    calls = {"n": 0}
    seen_keys: set[str] = set()

    def flaky_upload(_kind: str, payload: dict) -> bool:
        calls["n"] += 1
        if calls["n"] == 3:
            return False
        seen_keys.add(f"{payload['tenant_id']}:{payload['asset_id']}:{payload['sequence']}")
        return True

    r1 = agent2.sync_when_online(flaky_upload)
    assert r1["synced"] == 4 and r1["failed"] == 1 and r1["pending_remaining"] == 1
    r2 = agent2.sync_when_online(flaky_upload)
    assert r2["synced"] == 1 and r2["failed"] == 0 and r2["pending_remaining"] == 0
    assert len(seen_keys) == 5
    agent2.close()
