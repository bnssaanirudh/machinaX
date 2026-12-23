"""Reproducible performance, concurrency & DB query-plan benchmark suite (C181, C188).

Measures REAL timings on this host (zero invented numbers):
  - Hardware / OS / Python / CPU / RAM specs
  - Cold-start vs warm-start platform initialization
  - TCP HTTP API latency (p50/p95/p99) and RPS at concurrency c=1, 4, 8, 16 via httpx
  - Concurrent diagnostic inference throughput (cnn1d_uci447@1.1.0)
  - Telemetry ingestion throughput & SQLite read/write latency
  - Digital-twin update & counterfactual simulation latency
  - EXPLAIN QUERY PLAN verifying composite indexes (006_v1_indexes.sql)

Note: k6/locust binaries are not installed in this environment; load is executed with real
multi-threaded httpx against a live uvicorn TCP server.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import psutil

from machinasense.digital_twin.asset_twin import build_hydraulic_rig_twin
from machinasense.schemas_v2 import TelemetryEnvelopeV2
from machinasense.serving.diagnostic_service import DiagnosticService
from machinasense.serving.pipeline import load_recorded_hydraulic_cycle
from machinasense.serving.platform_api import create_platform_app
from machinasense.storage.repository import PlatformRepository

OUT_DIR = Path("artifacts/qualification/qual_20261223_v1")
OUT_JSON = OUT_DIR / "c181_benchmarks.json"
OUT_MD = Path("docs/V1_BENCHMARK_REPORT.md")


def _pcts(vals: list[float]) -> dict[str, float]:
    if not vals:
        return {"p50_ms": 0.0, "p95_ms": 0.0, "p99_ms": 0.0, "mean_ms": 0.0}
    arr = np.asarray(vals, dtype=np.float64)
    return {
        "p50_ms": round(float(np.percentile(arr, 50)), 3),
        "p95_ms": round(float(np.percentile(arr, 95)), 3),
        "p99_ms": round(float(np.percentile(arr, 99)), 3),
        "mean_ms": round(float(np.mean(arr)), 3),
    }


def _wait_http(url: str, timeout_s: float = 30.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            if httpx.get(url, timeout=1.5).status_code == 200:
                return
        except Exception:
            time.sleep(0.2)
    raise RuntimeError(f"Server did not start at {url}")


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    proc_self = psutil.Process(os.getpid())
    td = Path(tempfile.mkdtemp(prefix="msx_c181_"))
    db_file = td / "bench.db"
    jwt_sec = "c181-bench-ephemeral-jwt-secret-32-bytes!"
    demo_pw = "BenchOnlyPass!2026"

    # 1. Cold vs warm app init
    t0 = time.perf_counter()
    a_cold = create_platform_app(db_path=db_file, environment="local", jwt_secret=jwt_sec, seed_demo_tenant=True, demo_admin_password=demo_pw)
    cold_ms = (time.perf_counter() - t0) * 1000.0
    a_cold.state.repo.close()

    t1 = time.perf_counter()
    a_warm = create_platform_app(db_path=db_file, environment="local", jwt_secret=jwt_sec, seed_demo_tenant=True, demo_admin_password=demo_pw)
    warm_ms = (time.perf_counter() - t1) * 1000.0
    a_warm.state.repo.close()

    # 2. Direct model inference latency & digital-twin update latency
    svc = DiagnosticService.from_default_registry(allow_unverified_empty=False)
    cyc = load_recorded_hydraulic_cycle(cycle_index=0)
    # Warmup
    svc.diagnose(sample_id="w0", work_unit_id="u0", dataset_id=cyc["dataset_id"], group_id="bench", observed_until=60.0, channels=cyc["channels"], masks=cyc["masks"])
    infer_lats: list[float] = []
    twin = build_hydraulic_rig_twin("demo_org", "hyd_rig_01")
    twin_lats: list[float] = []
    for i in range(40):
        ti = time.perf_counter()
        rec, _ = svc.diagnose(sample_id=f"b_{i}", work_unit_id="u0", dataset_id=cyc["dataset_id"], group_id="bench", observed_until=float(i + 1) * 60.0, channels=cyc["channels"], masks=cyc["masks"])
        infer_lats.append((time.perf_counter() - ti) * 1000.0)
        tt = time.perf_counter()
        twin.apply_measured_diagnosis(labels=rec.predicted_labels, probabilities=rec.component_probabilities, uncertainty=rec.uncertainty, observed_until_s=rec.observed_until, model_id=rec.model_id)
        twin.simulate_operating_condition(load_factor=1.2, sensor_dropout_ratio=0.1)
        twin_lats.append((time.perf_counter() - tt) * 1000.0)

    # 3. DB write/read throughput & EXPLAIN QUERY PLAN (C188)
    repo = PlatformRepository(td / "db_bench.db")
    repo.create_org("org_b", "Bench Org")
    repo.upsert_asset("org_b", "rig_b", "hydraulic_test_rig", "Rig B")
    now_s = time.time()
    n_writes = 500
    w_lats: list[float] = []
    tw0 = time.perf_counter()
    for i in range(n_writes):
        s0 = time.perf_counter()
        repo.insert_telemetry_idempotent(
            TelemetryEnvelopeV2(
                tenant_id="org_b", asset_id="rig_b", sensor_id="PS1", source_protocol="json",
                acquisition_type="synthetic_fixture", sequence=i + 1, device_time_s=now_s + i * 0.1,
                ingest_time_s=now_s + i * 0.1, unit="bar", value=155.0 + (i % 5),
            )
        )
        w_lats.append((time.perf_counter() - s0) * 1000.0)
    db_write_eps = n_writes / max(1e-6, time.perf_counter() - tw0)

    r_lats: list[float] = []
    for _ in range(100):
        s0 = time.perf_counter()
        repo.query_telemetry("org_b", "rig_b", sensor_id="PS1", limit=120)
        r_lats.append((time.perf_counter() - s0) * 1000.0)

    explain_plans = {
        "assets_by_tenant_status": repo.explain_query("SELECT asset_id FROM assets WHERE tenant_id=? AND status=?", ("org_b", "NORMAL")),
        "diagnostics_by_tenant_model": repo.explain_query("SELECT diagnostic_id FROM diagnostics WHERE tenant_id=? AND model_id=? ORDER BY created_at DESC LIMIT 20", ("org_b", "cnn1d_uci447@1.1.0")),
        "incidents_by_tenant_state": repo.explain_query("SELECT incident_id FROM incident_reports WHERE tenant_id=? AND state=? ORDER BY created_at DESC LIMIT 20", ("org_b", "OPEN")),
        "telemetry_lookup": repo.explain_query("SELECT value FROM telemetry_points WHERE tenant_id=? AND asset_id=? AND sensor_id=? ORDER BY device_time_s DESC LIMIT 120", ("org_b", "rig_b", "PS1")),
    }
    repo.close()

    # 4. Real TCP HTTP concurrency benchmark against live uvicorn server (c=1, 4, 8, 16)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    api_code = (
        f"import uvicorn; from machinasense.serving.platform_api import create_platform_app; "
        f"app = create_platform_app(db_path=r'{db_file}', environment='local', jwt_secret='{jwt_sec}', "
        f"seed_demo_tenant=True, demo_admin_password='{demo_pw}', rate_limit_per_min=50000); "
        f"uvicorn.run(app, host='127.0.0.1', port={port}, log_level='warning')"
    )
    srv = subprocess.Popen([sys.executable, "-c", api_code], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    concurrency_results: list[dict[str, Any]] = []
    infer_conc_rps = 0.0
    infer_conc_pcts: dict[str, float] = {}
    try:
        base_url = f"http://127.0.0.1:{port}"
        _wait_http(f"{base_url}/health")
        tok = httpx.post(
            f"{base_url}/v2/auth/login",
            json={"tenant_id": "demo_org", "username": "demo_admin", "password": demo_pw},
            timeout=10.0,
        ).json()["access_token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        for conc in (1, 4, 8, 16):
            total_reqs = 160
            lats: list[float] = []
            errs = 0

            def _hit(_i: int) -> tuple[float, int]:
                s0 = time.perf_counter()
                resp = httpx.get(f"{base_url}/v2/fleet/overview", headers=hdr, timeout=10.0)
                return (time.perf_counter() - s0) * 1000.0, resp.status_code

            tb0 = time.perf_counter()
            with ThreadPoolExecutor(max_workers=conc) as ex:
                for fut in as_completed([ex.submit(_hit, i) for i in range(total_reqs)]):
                    ms, sc = fut.result()
                    lats.append(ms)
                    if sc != 200:
                        errs += 1
            dur_s = max(1e-6, time.perf_counter() - tb0)
            concurrency_results.append(
                {
                    "endpoint": "/v2/fleet/overview",
                    "concurrency": conc,
                    "requests": total_reqs,
                    "errors": errs,
                    "rps": round(total_reqs / dur_s, 2),
                    **_pcts(lats),
                }
            )

        # Concurrent HTTP inference via /v2/assets/hyd_rig_01/replay-recorded (c=4, 16 calls)
        inf_lats_http: list[float] = []

        def _hit_inf(i: int) -> tuple[float, int]:
            s0 = time.perf_counter()
            resp = httpx.post(
                f"{base_url}/v2/assets/hyd_rig_01/replay-recorded",
                json={"cycle_index": i % 10, "persist_telemetry": False},
                headers=hdr,
                timeout=30.0,
            )
            return (time.perf_counter() - s0) * 1000.0, resp.status_code

        ti0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=4) as ex:
            for fut in as_completed([ex.submit(_hit_inf, i) for i in range(16)]):
                ms, sc = fut.result()
                if sc == 200:
                    inf_lats_http.append(ms)
        infer_conc_rps = round(len(inf_lats_http) / max(1e-6, time.perf_counter() - ti0), 2)
        infer_conc_pcts = _pcts(inf_lats_http)
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
        shutil.rmtree(td, ignore_errors=True)

    rss_mb = round(proc_self.memory_info().rss / (1024 * 1024), 2)
    report: dict[str, Any] = {
        "suite": "c181_performance_benchmarks",
        "load_tool_note": "Executed with multi-threaded httpx against live TCP uvicorn server (k6/locust not installed on host).",
        "environment": {
            "os": platform.platform(),
            "python": platform.python_version(),
            "cpu_count_logical": psutil.cpu_count(logical=True),
            "ram_total_gb": round(psutil.virtual_memory().total / (1024**3), 2),
            "bench_process_rss_mb": rss_mb,
            "dataset_cycle_origin": cyc["acquisition_type"],
        },
        "startup": {"cold_init_ms": round(cold_ms, 2), "warm_init_ms": round(warm_ms, 2)},
        "direct_model_inference_cnn1d": _pcts(infer_lats),
        "digital_twin_update_and_sim": _pcts(twin_lats),
        "sqlite_wal_db": {
            "writes_n": n_writes,
            "write_events_per_s": round(db_write_eps, 2),
            "write_latency": _pcts(w_lats),
            "read_120pts_latency": _pcts(r_lats),
        },
        "http_api_concurrency": concurrency_results,
        "http_inference_c4": {"rps": infer_conc_rps, "n_ok": len(inf_lats_http), **infer_conc_pcts},
        "explain_query_plans": explain_plans,
    }
    OUT_JSON.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    md = [
        "# MachinaSense-X v1.0 Benchmark Report (`C181`, `C188`)",
        "",
        f"**Host:** {report['environment']['os']} · Python {report['environment']['python']} · {report['environment']['cpu_count_logical']} logical CPUs · {report['environment']['ram_total_gb']} GB RAM · Bench RSS: `{rss_mb} MB`",
        f"**Load Driver:** Multi-threaded `httpx` against live TCP `uvicorn` (`k6`/`locust` not installed). **Cycle origin:** `{cyc['acquisition_type']}`.",
        "",
        "## Startup, Inference, Twin & Storage",
        "| Operation | Metric |",
        "|---|---|",
        f"| App cold / warm init | `{report['startup']['cold_init_ms']} ms` / `{report['startup']['warm_init_ms']} ms` |",
        f"| Direct `cnn1d_uci447@1.1.0` inference (n=40) | p50 `{report['direct_model_inference_cnn1d']['p50_ms']} ms` · p95 `{report['direct_model_inference_cnn1d']['p95_ms']} ms` · p99 `{report['direct_model_inference_cnn1d']['p99_ms']} ms` |",
        f"| Digital-twin update + counterfactual sim | p50 `{report['digital_twin_update_and_sim']['p50_ms']} ms` · p99 `{report['digital_twin_update_and_sim']['p99_ms']} ms` |",
        f"| SQLite WAL write (`n={n_writes}`) | `{report['sqlite_wal_db']['write_events_per_s']} ev/s` · p50 `{report['sqlite_wal_db']['write_latency']['p50_ms']} ms` · p99 `{report['sqlite_wal_db']['write_latency']['p99_ms']} ms` |",
        f"| SQLite WAL read (`limit=120`) | p50 `{report['sqlite_wal_db']['read_120pts_latency']['p50_ms']} ms` · p99 `{report['sqlite_wal_db']['read_120pts_latency']['p99_ms']} ms` |",
        f"| Live HTTP `/replay-recorded` inference (`c=4`) | `{infer_conc_rps} req/s` · p50 `{infer_conc_pcts['p50_ms']} ms` · p95 `{infer_conc_pcts['p95_ms']} ms` |",
        "",
        "## HTTP `/v2/fleet/overview` Concurrency Scaling",
        "| Concurrency | Requests | Errors | RPS | p50 (ms) | p95 (ms) | p99 (ms) |",
        "|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in concurrency_results:
        md.append(f"| {row['concurrency']} | {row['requests']} | {row['errors']} | {row['rps']} | {row['p50_ms']} | {row['p95_ms']} | {row['p99_ms']} |")
    md.extend(["", "## SQLite `EXPLAIN QUERY PLAN` Index Verification (`C188`)"])
    for name, rows in explain_plans.items():
        details = "; ".join(str(r.get("detail", r)) for r in rows)
        md.append(f"- **`{name}`:** `{details}`")
    OUT_MD.write_text("\n".join(md) + "\n", encoding="utf-8")
    print(json.dumps({"cold_ms": cold_ms, "warm_ms": warm_ms, "db_write_eps": round(db_write_eps, 2), "http_c": concurrency_results, "http_infer_c4": infer_conc_rps}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
