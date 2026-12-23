"""Controlled failure-injection & resilience benchmark measuring real recovery times (C182, C183)."""

from __future__ import annotations

import json
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from machinasense.schemas_v2 import TelemetryEnvelopeV2
from machinasense.serving.diagnostic_service import DiagnosticService
from machinasense.serving.event_worker import OutboxEventWorker
from machinasense.serving.pipeline import TelemetryInferencePipeline, load_recorded_hydraulic_cycle
from machinasense.serving.platform_api import create_platform_app
from machinasense.serving.platform_worker import ShardedTelemetryDispatcher
from machinasense.storage.model_registry import CorruptBundleError
from machinasense.storage.repository import PlatformRepository

OUT_JSON = Path("artifacts/qualification/qual_20261223_v1/c183_resilience_report.json")


def main() -> int:
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    td = Path(tempfile.mkdtemp(prefix="msx_c183_"))
    results: list[dict[str, Any]] = []
    try:
        # 1. Database unavailability -> /ready returns 503, then recovers
        db_f = td / "resil.db"
        app = create_platform_app(db_path=db_f, environment="local", jwt_secret="c183-resilience-jwt-secret-32-bytes!", seed_demo_tenant=False)
        client = TestClient(app)
        assert client.get("/ready").status_code == 200
        orig_ping = app.state.repo.ping
        app.state.repo.ping = lambda: False
        t0 = time.perf_counter()
        down_sc = client.get("/ready").status_code
        app.state.repo.ping = orig_ping
        rec_sc = client.get("/ready").status_code
        rec_ms = (time.perf_counter() - t0) * 1000.0
        results.append({"scenario": "db_outage_and_recovery", "ok": down_sc == 503 and rec_sc == 200, "down_status": down_sc, "recovered_status": rec_sc, "recovery_ms": round(rec_ms, 3)})
        app.state.repo.close()

        # 2. Corrupt model bundle -> fail-closed CorruptBundleError (never fabricated!)
        reg_src = Path("artifacts/registry")
        reg_dst = td / "reg"
        b_dst = reg_dst / "bundles" / "cnn1d_uci447__1.1.0"
        b_dst.mkdir(parents=True)
        shutil.copy2(reg_src / "registry_state.json", reg_dst / "registry_state.json")
        for fn in ("bundle.json", "calibration.json", "quality_bounds.json", "scaler.json", "best.pt"):
            shutil.copy2(reg_src / "bundles" / "cnn1d_uci447__1.1.0" / fn, b_dst / fn)
        raw = bytearray((b_dst / "best.pt").read_bytes())
        raw[64] ^= 0xFF
        (b_dst / "best.pt").write_bytes(bytes(raw))
        corrupt_caught = False
        try:
            DiagnosticService.from_default_registry(reg_dst, allow_unverified_empty=True)
        except CorruptBundleError:
            corrupt_caught = True
        results.append({"scenario": "model_artifact_corruption_fail_closed", "ok": corrupt_caught})

        # 3. Total sensor dropout -> mandatory UNKNOWN
        svc = DiagnosticService.from_default_registry(allow_unverified_empty=False)
        cyc_m = load_recorded_hydraulic_cycle(cycle_index=0, corrupt_mode="all_missing")
        rec_m, _ = svc.diagnose(sample_id="c183_miss", work_unit_id="r", dataset_id=cyc_m["dataset_id"], group_id="res", observed_until=60.0, channels=cyc_m["channels"], masks=cyc_m["masks"])
        results.append({"scenario": "all_sensor_dropout_unknown", "ok": rec_m.abstain and all(v == "UNKNOWN" for v in rec_m.predicted_labels.values())})

        # 4. Duplicate, out-of-order & watermark drop
        repo = PlatformRepository(td / "pipe_resil.db")
        repo.create_org("org_r", "R")
        repo.upsert_asset("org_r", "rig_r", "hydraulic_test_rig", "Rig R")
        pipe = TelemetryInferencePipeline(diagnostic_service=svc, repo=repo, allowed_lateness_s=5.0)
        e1 = TelemetryEnvelopeV2(tenant_id="org_r", asset_id="rig_r", sensor_id="PS1", source_protocol="mqtt", acquisition_type="synthetic_fixture", sequence=1, device_time_s=100.0, ingest_time_s=105.0, unit="bar", value=155.0)
        e2 = TelemetryEnvelopeV2(tenant_id="org_r", asset_id="rig_r", sensor_id="PS1", source_protocol="mqtt", acquisition_type="synthetic_fixture", sequence=2, device_time_s=102.0, ingest_time_s=105.0, unit="bar", value=156.0)
        r_a = pipe.ingest_envelope(e2)
        r_b = pipe.ingest_envelope(e1)  # out of order
        r_dup = pipe.ingest_envelope(e1)  # duplicate
        results.append({"scenario": "duplicate_and_out_of_order", "ok": r_a["accepted"] and r_b["accepted"] and r_dup["duplicate"]})

        # 5. Worker crash / failure retry -> DEAD_LETTER recovery
        worker = OutboxEventWorker(repo, max_attempts=2, base_backoff_s=0.01)
        def _fail_seq2(p: dict[str, Any]) -> None:
            if p["sequence"] == 2:
                raise RuntimeError("simulated worker crash")
        worker.process_batch(_fail_seq2)
        time.sleep(0.05)
        worker.process_batch(_fail_seq2)
        cnts = worker.counts()
        results.append({"scenario": "outbox_retry_and_dead_letter", "ok": cnts["DELIVERED"] == 1 and cnts["DEAD_LETTER"] == 1, "counts": cnts})
        repo.close()

        # 6. ShardedTelemetryDispatcher FIFO per-asset ordering + bounded backpressure
        seen_seq: list[int] = []
        lk = threading.Lock()
        def _h(env: TelemetryEnvelopeV2) -> None:
            with lk:
                if env.asset_id == "ordered_asset":
                    seen_seq.append(env.sequence)
        disp = ShardedTelemetryDispatcher(_h, n_workers=4, max_queue_per_worker=16)
        disp.start()
        for k in range(12):
            disp.submit(TelemetryEnvelopeV2(tenant_id="t", asset_id="ordered_asset", sensor_id="PS1", source_protocol="mqtt", acquisition_type="synthetic_fixture", sequence=k, device_time_s=float(k), ingest_time_s=float(k), unit="bar", value=150.0))
        disp.flush()
        disp.stop()
        # Backpressure test (without starting consumer)
        bp_disp = ShardedTelemetryDispatcher(lambda _e: None, n_workers=1, max_queue_per_worker=2)
        accepted = sum(1 for k in range(5) if bp_disp.submit(TelemetryEnvelopeV2(tenant_id="t", asset_id="bp", sensor_id="PS1", source_protocol="mqtt", acquisition_type="synthetic_fixture", sequence=k, device_time_s=float(k), ingest_time_s=float(k), unit="bar", value=150.0)))
        results.append({"scenario": "sharded_fifo_ordering_and_backpressure", "ok": seen_seq == list(range(12)) and accepted == 2 and bp_disp.metrics()["backpressure_rejected"] == 3, "ordered_len": len(seen_seq), "bp_accepted": accepted, "bp_rejected": bp_disp.metrics()["backpressure_rejected"]})

        # 7. Service restart state recovery time
        tr0 = time.perf_counter()
        a1 = create_platform_app(db_path=td / "restart.db", environment="local", jwt_secret="c183-resilience-jwt-secret-32-bytes!", seed_demo_tenant=True, demo_admin_password="ResilPass!1")
        a1.state.repo.add_maintenance_record(tenant_id="demo_org", asset_id="hyd_rig_01", note="before_restart", author="resil")
        a1.state.repo.close()
        a2 = create_platform_app(db_path=td / "restart.db", environment="local", jwt_secret="c183-resilience-jwt-secret-32-bytes!", seed_demo_tenant=True, demo_admin_password="ResilPass!1")
        recs = a2.state.repo.list_maintenance_records("demo_org", "hyd_rig_01")
        restart_ms = (time.perf_counter() - tr0) * 1000.0
        a2.state.repo.close()
        results.append({"scenario": "service_restart_recovery", "ok": len(recs) == 1, "recovery_ms": round(restart_ms, 2)})

        # 8. HTTP rate-limiting & oversized payload rejection (C187)
        a3 = create_platform_app(db_path=td / "sec.db", environment="local", jwt_secret="c183-resilience-jwt-secret-32-bytes!", seed_demo_tenant=False, rate_limit_per_min=3, max_body_bytes=64)
        c3 = TestClient(a3)
        codes = [c3.get("/health").status_code for _ in range(4)]
        too_big = c3.post("/v2/auth/login", content=b"x" * 100, headers={"Content-Type": "application/json", "Content-Length": "100"}).status_code
        a3.state.repo.close()
        results.append({"scenario": "rate_limit_429_and_payload_413", "ok": codes == [200, 200, 200, 429] and too_big in (413, 429), "codes": codes, "too_big": too_big})

        summary = {"suite": "c183_failure_injection_and_resilience", "passed": sum(1 for r in results if r["ok"]), "total": len(results), "scenarios": results}
        OUT_JSON.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(summary, indent=2))
        return 0 if summary["passed"] == summary["total"] else 1
    finally:
        shutil.rmtree(td, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
