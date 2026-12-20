"""Sustained multi-asset reliability test (C108). Honestly records actual duration (NOT 24h claim)."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
import torch

from machinasense.replay.industrial_gateway import IndustrialGateway
from machinasense.schemas import PredictionRecord
from machinasense.schemas_v2 import TelemetryEnvelopeV2
from machinasense.storage.sqlite_audit import SQLiteAuditStore


def _rss_mb() -> float:
    import ctypes
    from ctypes import wintypes

    try:
        import psutil  # type: ignore[import-untyped]

        return float(psutil.Process(os.getpid()).memory_info().rss) / (1024.0 * 1024.0)
    except Exception:
        pass
    try:

        class _PMC(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        pmc = _PMC()
        pmc.cb = ctypes.sizeof(_PMC)
        k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        h = k32.GetCurrentProcess()
        fn = k32.K32GetProcessMemoryInfo
        fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
        fn.restype = wintypes.BOOL
        if fn(h, ctypes.byref(pmc), pmc.cb):
            return float(pmc.WorkingSetSize) / (1024.0 * 1024.0)
    except Exception:
        pass
    return -1.0


def main() -> int:
    torch.set_num_threads(1)
    n_assets = 4
    events_per_asset = 500
    gw = IndustrialGateway(max_buffer_per_asset=128, backpressure_policy="drop_oldest", max_clock_skew_s=5.0)
    lats_ms: list[float] = []
    lat_lock = threading.Lock()
    rss_start = _rss_mb()
    cpu_start = time.process_time()
    wall_start = time.perf_counter()

    with tempfile.TemporaryDirectory() as td:
        store = SQLiteAuditStore(Path(td) / "soak.db")

        def worker(ai: int) -> None:
            asset = f"rig_{ai}"
            for seq in range(events_per_asset):
                t0 = time.perf_counter()
                now = time.time()
                env = TelemetryEnvelopeV2(
                    tenant_id="soak_tenant",
                    asset_id=asset,
                    sensor_id="PS1",
                    source_protocol="replay",
                    acquisition_type="synthetic_fixture",
                    sequence=seq,
                    device_time_s=now,
                    ingest_time_s=now + 0.01,
                    unit="bar",
                    value=150.0 + (seq % 10),
                )
                gw.ingest(env)
                drained = gw.drain_asset("soak_tenant", asset, max_items=4)
                if drained:
                    rec = PredictionRecord(
                        sample_id=f"{asset}_{seq}",
                        work_unit_id=asset,
                        dataset_id="fixture_hydraulic",
                        group_id="soak",
                        observed_until=float(seq + 1),
                        model_id="soak_stub",
                        model_hash="0" * 64,
                        input_manifest_hash="1" * 64,
                        prediction_time="2026-12-20T00:00:00Z",
                        component_probabilities={"cooler_condition": {"3": 0.1, "20": 0.1, "100": 0.8}},
                        predicted_labels={"cooler_condition": "100"},
                        latency_ms=0.2,
                    ).sealed()
                    store.record_prediction_atomic(rec, event_key=f"{asset}:{seq}")
                with lat_lock:
                    lats_ms.append((time.perf_counter() - t0) * 1000.0)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(n_assets)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        wall_s = time.perf_counter() - wall_start
        cpu_s = time.process_time() - cpu_start
        rss_end = _rss_mb()
        chain_ok, chain_msg = store.verify_integrity_chain()
        rows = store.count_predictions()
        store.close()

    arr = np.asarray(lats_ms, dtype=np.float64)
    gh = gw.health()
    report = {
        "ticket": "C108",
        "scope": "short_sustained_local_multi_asset_soak_NOT_24h_production_soak",
        "target_24h_completed": False,
        "assets": n_assets,
        "events_total": n_assets * events_per_asset,
        "actual_duration_s": round(wall_s, 3),
        "cpu_time_s": round(cpu_s, 3),
        "avg_cpu_util_pct_single_core": round(100.0 * cpu_s / max(wall_s, 1e-9), 1),
        "logical_cpus": os.cpu_count() or 1,
        "throughput_events_per_s": round((n_assets * events_per_asset) / max(wall_s, 1e-9), 1),
        "latency_p50_ms": round(float(np.percentile(arr, 50)), 3),
        "latency_p95_ms": round(float(np.percentile(arr, 95)), 3),
        "latency_p99_ms": round(float(np.percentile(arr, 99)), 3),
        "rss_start_mb": round(rss_start, 2),
        "rss_end_mb": round(rss_end, 2),
        "rss_delta_mb": round(rss_end - rss_start, 2),
        "dropped_backpressure": gh["dropped_backpressure_total"],
        "rejected": gh["rejected_total"],
        "sqlite_rows": rows,
        "sqlite_chain_ok": chain_ok,
        "sqlite_chain_msg": chain_msg,
    }
    out_p = Path("artifacts/benchmarks/phase11_reliability_soak.json")
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if (chain_ok and rows == n_assets * events_per_asset and gh["dropped_backpressure_total"] == 0) else 1


if __name__ == "__main__":
    raise SystemExit(main())
