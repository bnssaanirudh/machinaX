"""C202 + C206 comparison benchmark across all 3 SHA-256-verified bundles & HTTP replay path."""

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

from machinasense.reliability.shadow import compare_shadow_predictions
from machinasense.serving.diagnostic_service import DiagnosticService
from machinasense.serving.pipeline import load_recorded_hydraulic_cycle
from machinasense.storage.model_registry import write_canonical_json_lf

OUT_JSON = Path("artifacts/qualification/qual_20261223_v1rc2/c202_c206_benchmarks.json")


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
    svc = DiagnosticService.from_default_registry(allow_unverified_empty=False)
    cycs = [load_recorded_hydraulic_cycle(cycle_index=i) for i in range(20)]
    miss_cyc = load_recorded_hydraulic_cycle(cycle_index=0, corrupt_mode="all_missing")

    model_bench: dict[str, Any] = {}
    shadow_recs: dict[str, list[dict[str, Any]]] = {}
    for mid in ("cnn1d_uci447@1.1.0", "xgb_uci447@1.0.0", "ensemble_uci447@1.0.0"):
        # Warmup
        svc.diagnose(sample_id="w", work_unit_id="u", dataset_id=cycs[0]["dataset_id"], group_id="b", observed_until=60.0, channels=cycs[0]["channels"], masks=cycs[0]["masks"], model_id=mid, compute_attribution=True)
        d_lats, o_lats = [], []
        recs = []
        for i, c in enumerate(cycs):
            t0 = time.perf_counter()
            r, _ = svc.diagnose(sample_id=f"d_{i}", work_unit_id="u", dataset_id=c["dataset_id"], group_id="b", observed_until=float(i + 1) * 60.0, channels=c["channels"], masks=c["masks"], model_id=mid, compute_attribution=False)
            d_lats.append((time.perf_counter() - t0) * 1000.0)
            recs.append(r.model_dump(mode="json"))
            t1 = time.perf_counter()
            svc.diagnose(sample_id=f"o_{i}", work_unit_id="u", dataset_id=c["dataset_id"], group_id="b", observed_until=float(i + 1) * 60.0, channels=c["channels"], masks=c["masks"], model_id=mid, compute_attribution=True)
            o_lats.append((time.perf_counter() - t1) * 1000.0)
        shadow_recs[mid] = recs
        rm, _ = svc.diagnose(sample_id="m", work_unit_id="u", dataset_id=miss_cyc["dataset_id"], group_id="b", observed_until=60.0, channels=miss_cyc["channels"], masks=miss_cyc["masks"], model_id=mid)
        model_bench[mid] = {
            "direct_infer": _pcts(d_lats),
            "infer_plus_batched_occlusion": _pcts(o_lats),
            "all_missing_abstain": bool(rm.abstain),
            "all_missing_labels": rm.predicted_labels,
        }

    # True DISTINCT-model shadow comparisons (C203)
    shadow = {
        "cnn_vs_ensemble": compare_shadow_predictions(shadow_recs["cnn1d_uci447@1.1.0"], shadow_recs["ensemble_uci447@1.0.0"]),
        "cnn_vs_xgb": compare_shadow_predictions(shadow_recs["cnn1d_uci447@1.1.0"], shadow_recs["xgb_uci447@1.0.0"]),
        "xgb_vs_ensemble": compare_shadow_predictions(shadow_recs["xgb_uci447@1.0.0"], shadow_recs["ensemble_uci447@1.0.0"]),
    }

    # Live HTTP /replay-recorded benchmark (c=4, 16 reqs, same shape as C181 baseline 4.4 req/s / 902.07 ms!)
    td = Path(tempfile.mkdtemp(prefix="msx_c206_"))
    db_file = td / "c206.db"
    jwt_sec = "c206-bench-ephemeral-jwt-secret-32-bytes!"
    demo_pw = "BenchC206!2026"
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
    try:
        base = f"http://127.0.0.1:{port}"
        _wait_http(f"{base}/health")
        tok = httpx.post(f"{base}/v2/auth/login", json={"tenant_id": "demo_org", "username": "demo_admin", "password": demo_pw}, timeout=10.0).json()["access_token"]
        hdr = {"Authorization": f"Bearer {tok}"}
        # Warmup 2 calls (populate cycle cache)
        for i in range(2):
            httpx.post(f"{base}/v2/assets/hyd_rig_01/replay-recorded", json={"cycle_index": i, "persist_telemetry": False}, headers=hdr, timeout=30.0)

        http_results: dict[str, Any] = {}
        for mode_name, persist in (("replay_no_persist_c4", False), ("replay_with_180pt_persist_c4", True)):
            lats = []
            t0 = time.perf_counter()

            def _hit(i: int, _p: bool = persist) -> tuple[float, int]:
                s0 = time.perf_counter()
                r = httpx.post(f"{base}/v2/assets/hyd_rig_01/replay-recorded", json={"cycle_index": i % 10, "persist_telemetry": _p}, headers=hdr, timeout=30.0)
                return (time.perf_counter() - s0) * 1000.0, r.status_code

            with ThreadPoolExecutor(max_workers=4) as ex:
                for fut in as_completed([ex.submit(_hit, i) for i in range(16)]):
                    ms, sc = fut.result()
                    if sc == 200:
                        lats.append(ms)
            http_results[mode_name] = {"rps": round(len(lats) / max(1e-6, time.perf_counter() - t0), 2), "n_ok": len(lats), **_pcts(lats)}
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
        shutil.rmtree(td, ignore_errors=True)

    rss_mb = round(psutil.Process().memory_info().rss / (1024 * 1024), 2)
    report = {
        "suite": "c202_c206_benchmarks_and_shadow",
        "baseline_c181_http_replay_no_persist_c4": {"rps": 4.4, "p50_ms": 902.071, "p95_ms": 944.294, "p99_ms": 958.344},
        "optimizations_applied": [
            "Read-only parsed_cache.npz & split_manifest.json cached in memory (never caches predictions)",
            "Batched single-pass L1 occlusion across all 17 present channels instead of 17 sequential calls",
            "Single-transaction insert_telemetry_batch() replacing 180 individual SQLite commits",
        ],
        "rss_mb_all_3_bundles_loaded": rss_mb,
        "models": model_bench,
        "http_replay_after_c206": http_results,
        "distinct_shadow_comparisons": shadow,
    }
    write_canonical_json_lf(OUT_JSON, report)
    print(json.dumps({"models": model_bench, "http_replay_after_c206": http_results, "rss_mb": rss_mb}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
