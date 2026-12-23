"""C214 memory & inference runtime benchmark after bounded LRU(16) cache + XGB inplace_predict()."""

from __future__ import annotations

import json
import os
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

from machinasense.serving.diagnostic_service import DiagnosticService
from machinasense.serving.pipeline import cycle_cache_stats, load_recorded_hydraulic_cycle
from machinasense.storage.model_registry import write_canonical_json_lf

OUT_JSON = Path("artifacts/qualification/qual_20261223_v1rc3/c214_memory_and_latency.json")


def _pcts(vals: list[float]) -> dict[str, float]:
    a = np.asarray(vals, dtype=np.float64)
    return {
        "p50_ms": round(float(np.percentile(a, 50)), 3),
        "p95_ms": round(float(np.percentile(a, 95)), 3),
        "p99_ms": round(float(np.percentile(a, 99)), 3),
        "mean_ms": round(float(np.mean(a)), 3),
    }


def _wait_http(url: str, timeout_s: float = 30.0) -> None:
    dl = time.monotonic() + timeout_s
    while time.monotonic() < dl:
        try:
            if httpx.get(url, timeout=1.5).status_code == 200:
                return
        except Exception:
            time.sleep(0.2)
    raise RuntimeError(f"Timeout waiting for {url}")


def main() -> int:
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    proc = psutil.Process(os.getpid())
    rss_start_mb = round(proc.memory_info().rss / (1024 * 1024), 2)

    svc = DiagnosticService.from_default_registry(allow_unverified_empty=False)
    rss_after_models_mb = round(proc.memory_info().rss / (1024 * 1024), 2)
    cycs = [load_recorded_hydraulic_cycle(cycle_index=i) for i in range(20)]  # exercises LRU eviction (20 > 16!)
    rss_after_20_cycles_mb = round(proc.memory_info().rss / (1024 * 1024), 2)
    lru_stat = cycle_cache_stats()

    model_bench: dict[str, Any] = {}
    for mid in ("cnn1d_uci447@1.1.0", "xgb_uci447@1.0.0", "ensemble_uci447@1.0.0"):
        svc.diagnose(sample_id="w", work_unit_id="u", dataset_id=cycs[0]["dataset_id"], group_id="b", observed_until=60.0, channels=cycs[0]["channels"], masks=cycs[0]["masks"], model_id=mid, compute_attribution=True)
        dl, ol = [], []
        for i, c in enumerate(cycs):
            t0 = time.perf_counter()
            svc.diagnose(sample_id=f"d_{i}", work_unit_id="u", dataset_id=c["dataset_id"], group_id="b", observed_until=float(i + 1) * 60.0, channels=c["channels"], masks=c["masks"], model_id=mid, compute_attribution=False)
            dl.append((time.perf_counter() - t0) * 1000.0)
            t1 = time.perf_counter()
            svc.diagnose(sample_id=f"o_{i}", work_unit_id="u", dataset_id=c["dataset_id"], group_id="b", observed_until=float(i + 1) * 60.0, channels=c["channels"], masks=c["masks"], model_id=mid, compute_attribution=True)
            ol.append((time.perf_counter() - t1) * 1000.0)
        model_bench[mid] = {"direct_infer": _pcts(dl), "infer_plus_batched_occ": _pcts(ol)}

    rss_end_mb = round(proc.memory_info().rss / (1024 * 1024), 2)

    # Live HTTP replay (c=1, 4, 8) against separate uvicorn server
    td = Path(tempfile.mkdtemp(prefix="msx_c214_"))
    db_file = td / "c214.db"
    jwt_sec = "c214-bench-ephemeral-jwt-secret-32-bytes!"
    demo_pw = "BenchC214!2026"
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
    http_res: list[dict[str, Any]] = []
    server_rss_mb = 0.0
    try:
        base = f"http://127.0.0.1:{port}"
        _wait_http(f"{base}/health")
        tok = httpx.post(f"{base}/v2/auth/login", json={"tenant_id": "demo_org", "username": "demo_admin", "password": demo_pw}, timeout=10.0).json()["access_token"]
        hdr = {"Authorization": f"Bearer {tok}"}
        # Warmup 2 calls
        for i in range(2):
            httpx.post(f"{base}/v2/assets/hyd_rig_01/replay-recorded", json={"cycle_index": i, "persist_telemetry": False}, headers=hdr, timeout=30.0)
        for conc in (1, 4, 8):
            lats, errs = [], 0
            t0 = time.perf_counter()

            def _hit(i: int) -> tuple[float, int]:
                s0 = time.perf_counter()
                r = httpx.post(f"{base}/v2/assets/hyd_rig_01/replay-recorded", json={"cycle_index": i % 10, "persist_telemetry": False}, headers=hdr, timeout=30.0)
                return (time.perf_counter() - s0) * 1000.0, r.status_code

            with ThreadPoolExecutor(max_workers=conc) as ex:
                for fut in as_completed([ex.submit(_hit, i) for i in range(16)]):
                    ms, sc = fut.result()
                    if sc == 200:
                        lats.append(ms)
                    else:
                        errs += 1
            http_res.append({"concurrency": conc, "errors": errs, "rps": round(len(lats) / max(1e-6, time.perf_counter() - t0), 2), **_pcts(lats)})
        proc_srv = psutil.Process(srv.pid)
        server_rss_mb = round((proc_srv.memory_info().rss + sum(ch.memory_info().rss for ch in proc_srv.children(recursive=True))) / (1024 * 1024), 2)
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
        shutil.rmtree(td, ignore_errors=True)

    report = {
        "suite": "c214_memory_and_inference_optimization",
        "baseline_c206_rss_mb": 788.83,
        "rss_mb": {
            "start": rss_start_mb,
            "after_all_3_bundles_loaded": rss_after_models_mb,
            "after_20_cycles_lru_eviction": rss_after_20_cycles_mb,
            "bench_process_end": rss_end_mb,
            "live_uvicorn_server_after_warmup_and_load": server_rss_mb,
        },
        "cycle_lru_stats": lru_stat,
        "models_after_inplace_predict": model_bench,
        "http_replay_concurrency": http_res,
    }
    write_canonical_json_lf(OUT_JSON, report)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
