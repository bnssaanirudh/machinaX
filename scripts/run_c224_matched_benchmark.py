"""C224 matched runtime benchmark comparing active ensemble_uci447@1.0.0 with persist=False & persist=True."""

from __future__ import annotations

import json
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

from machinasense.storage.model_registry import write_canonical_json_lf

OUT_JSON = Path("artifacts/qualification/qual_20261224_v1rc4/c224_matched_benchmark.json")


def _pcts(vals: list[float]) -> dict[str, float]:
    a = np.asarray(vals, dtype=np.float64)
    return {
        "p50_ms": round(float(np.percentile(a, 50)), 3),
        "p95_ms": round(float(np.percentile(a, 95)), 3),
        "p99_ms": round(float(np.percentile(a, 99)), 3),
        "mean_ms": round(float(np.mean(a)), 3),
    }


def _wait_http(url: str, timeout_s: float = 35.0) -> None:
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
    td = Path(tempfile.mkdtemp(prefix="msx_c224_"))
    db_file = td / "c224.db"
    jwt_sec = "c224-matched-bench-jwt-secret-32bytes-ok!"
    demo_pw = "BenchC224!2026"
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    api_code = (
        f"import uvicorn; from machinasense.serving.platform_api import create_platform_app; "
        f"app = create_platform_app(db_path=r'{db_file}', environment='local', jwt_secret='{jwt_sec}', "
        f"seed_demo_tenant=True, demo_admin_password='{demo_pw}', rate_limit_per_min=50000); "
        f"uvicorn.run(app, host='127.0.0.1', port={port}, log_level='warning')"
    )
    srv = subprocess.Popen([sys.executable, "-c", api_code], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    rows: list[dict[str, Any]] = []
    try:
        base = f"http://127.0.0.1:{port}"
        _wait_http(f"{base}/health")
        tok = httpx.post(f"{base}/v2/auth/login", json={"tenant_id": "demo_org", "username": "demo_admin", "password": demo_pw}, timeout=10.0).json()["access_token"]
        hdr = {"Authorization": f"Bearer {tok}"}
        for i in range(2):
            httpx.post(f"{base}/v2/assets/hyd_rig_01/replay-recorded", json={"cycle_index": i, "persist_telemetry": False}, headers=hdr, timeout=30.0)
        for persist in (False, True):
            for conc in (1, 4, 8):
                lats, errs = [], 0
                t0 = time.perf_counter()

                def _hit(i: int, _p: bool = persist) -> tuple[float, int]:
                    s0 = time.perf_counter()
                    r = httpx.post(f"{base}/v2/assets/hyd_rig_01/replay-recorded", json={"cycle_index": i % 10, "persist_telemetry": _p}, headers=hdr, timeout=30.0)
                    return (time.perf_counter() - s0) * 1000.0, r.status_code

                with ThreadPoolExecutor(max_workers=conc) as ex:
                    for fut in as_completed([ex.submit(_hit, i) for i in range(16)]):
                        ms, sc = fut.result()
                        if sc == 200:
                            lats.append(ms)
                        else:
                            errs += 1
                rows.append({"persist_telemetry": persist, "concurrency": conc, "errors": errs, "rps": round(len(lats) / max(1e-6, time.perf_counter() - t0), 2), **_pcts(lats)})
        proc = psutil.Process(srv.pid)
        rss_mb = round((proc.memory_info().rss + sum(ch.memory_info().rss for ch in proc.children(recursive=True))) / (1024 * 1024), 2)
        cpu_pct = round(proc.cpu_percent(interval=0.2), 1)
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
        shutil.rmtree(td, ignore_errors=True)

    report = {
        "suite": "c224_matched_benchmark_v1_0_0_rc4",
        "active_model": "ensemble_uci447@1.0.0",
        "cache_state": "LRU(16) decimated <=240pt + C221 per-inference registry sync",
        "live_server_rss_mb": rss_mb,
        "cpu_pct_sample": cpu_pct,
        "results": rows,
    }
    write_canonical_json_lf(OUT_JSON, report)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
