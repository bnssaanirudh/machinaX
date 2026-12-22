"""W18 reliability preflight harness with periodic telemetry, fault injection, and SLO check.

Runs a genuine uninterrupted timed local soak (default 60s preflight; configurable via --duration-s).
NEVER fabricates elapsed duration; records exact wall-clock start/end UTC and final DB integrity.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import shutil
import tempfile
import time
from ctypes import wintypes
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import ValidationError

from machinasense.replay.industrial_gateway import IndustrialGateway
from machinasense.schemas import PredictionRecord
from machinasense.schemas_v2 import TelemetryEnvelopeV2
from machinasense.storage.sqlite_audit import SQLiteAuditStore


def _rss_mb() -> float:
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
        windll = getattr(ctypes, "windll", None)
        if windll is None:
            return -1.0
        k32 = windll.kernel32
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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration-s", type=float, default=60.0)
    ap.add_argument("--out", type=Path, default=Path("artifacts/qualification/qual_20261221_v030/soak/preflight_60s.json"))
    ap.add_argument("--z13-faults", action="store_true", help="Inject periodic duplicate, late/out-of-order, malformed & tenant-isolation fault probes.")
    args = ap.parse_args(argv)

    start_utc = datetime.now(UTC).isoformat()
    t0_wall = time.monotonic()
    cpu0 = time.process_time()
    rss0 = _rss_mb()
    rss_peak = rss0
    disk_start_gib = shutil.disk_usage(".").free / (1024 ** 3)

    gw = IndustrialGateway(max_buffer_per_asset=128, backpressure_policy="drop_oldest", max_clock_skew_s=5.0)
    n_assets = 4
    seq = 0
    malformed_rejected = 0
    tenant_isolation_rejected = 0
    late_ooo_injected = 0
    lats_ms: list[float] = []
    samples: list[dict[str, Any]] = []
    next_snap = t0_wall + 60.0 if args.duration_s >= 600.0 else t0_wall + 10.0

    with tempfile.TemporaryDirectory() as td:
        store = SQLiteAuditStore(Path(td) / "preflight.db")
        while (time.monotonic() - t0_wall) < args.duration_s:
            seq += 1
            asset = f"rig_{seq % n_assets}"
            t_ev0 = time.perf_counter()
            now = time.time()
            # Periodic same-asset duplicate every 200 events (round-robin stride = n_assets)
            ev_seq = seq - n_assets if (seq > n_assets and seq % 200 == 0) else seq
            ev_dt = now
            if args.z13_faults and seq % 500 == 0 and ev_seq == seq:
                ev_dt = now - 12.0  # triggers CLOCK_SKEW (>5s) and OUT_OF_ORDER
                late_ooo_injected += 1
            if args.z13_faults and seq % 400 == 0:
                try:
                    TelemetryEnvelopeV2(
                        tenant_id="soak_t", asset_id=asset, sensor_id="PS1", source_protocol="replay",
                        acquisition_type="synthetic_fixture", sequence=seq + 999999, device_time_s=now,
                        ingest_time_s=now, unit="bar", value=float("nan"),
                    )
                except ValidationError:
                    malformed_rejected += 1
                try:
                    q = gw.get_or_create_queue("soak_t", asset) if hasattr(gw, "get_or_create_queue") else gw._queues.get(("soak_t", asset))
                    if q is not None:
                        bad_t = TelemetryEnvelopeV2(
                            tenant_id="wrong_tenant", asset_id=asset, sensor_id="PS1", source_protocol="replay",
                            acquisition_type="synthetic_fixture", sequence=seq + 999998, device_time_s=now,
                            ingest_time_s=now, unit="bar", value=100.0,
                        )
                        q.ingest(bad_t)
                except ValueError:
                    tenant_isolation_rejected += 1
            env = TelemetryEnvelopeV2(
                tenant_id="soak_t", asset_id=asset, sensor_id="PS1", source_protocol="replay",
                acquisition_type="synthetic_fixture", sequence=ev_seq, device_time_s=ev_dt, ingest_time_s=now + 0.01,
                unit="bar", value=155.0 + (seq % 12),
            )
            st = gw.ingest(env)
            drained = gw.drain_asset("soak_t", asset, max_items=4)
            for item in drained:
                rec = PredictionRecord(
                    sample_id=f"{asset}_{item.sequence}", work_unit_id=asset, dataset_id="fixture_hydraulic",
                    group_id="preflight", observed_until=float(item.sequence), model_id="preflight_stub",
                    model_hash="0" * 64, input_manifest_hash="1" * 64, prediction_time="2026-12-21T00:00:00Z",
                    component_probabilities={"cooler_condition": {"3": 0.1, "20": 0.1, "100": 0.8}},
                    predicted_labels={"cooler_condition": "100"}, latency_ms=0.1,
                ).sealed()
                store.record_prediction_atomic(rec, event_key=f"{asset}:{item.sequence}")
            if st == "ACCEPTED":
                lats_ms.append((time.perf_counter() - t_ev0) * 1000.0)
            if time.monotonic() >= next_snap:
                cur_rss = _rss_mb()
                rss_peak = max(rss_peak, cur_rss)
                samples.append({
                    "elapsed_s": round(time.monotonic() - t0_wall, 1),
                    "events": seq,
                    "rss_mb": round(cur_rss, 2),
                    "p95_ms_so_far": round(float(np.percentile(lats_ms, 95)), 3) if lats_ms else 0.0,
                })
                next_snap += 60.0 if args.duration_s >= 600.0 else 10.0
            # Target ~100 events/s paced load so CPU stays realistic
            time.sleep(0.008)

        elapsed_s = time.monotonic() - t0_wall
        cpu_s = time.process_time() - cpu0
        rss_end = _rss_mb()
        rss_peak = max(rss_peak, rss_end)
        disk_end_gib = shutil.disk_usage(".").free / (1024 ** 3)
        chain_ok, chain_msg = store.verify_integrity_chain()
        rows = store.count_predictions()
        store.close()

    arr = np.asarray(lats_ms, dtype=np.float64)
    steady = arr[100:] if arr.size > 200 else arr
    gh = gw.health()
    end_utc = datetime.now(UTC).isoformat()
    reconciled = (seq == gh["accepted_total"] + gh["duplicates_total"] + gh["dropped_backpressure_total"])
    slos = {
        "p95_le_50ms": float(np.percentile(steady, 95)) <= 50.0,
        "p99_le_100ms": float(np.percentile(steady, 99)) <= 100.0,
        "zero_dropped": gh["dropped_backpressure_total"] == 0,
        "exact_event_reconciliation": reconciled,
        "hash_chain_valid": chain_ok,
    }
    report = {
        "ticket": "C108_Z13_preflight" if args.z13_faults else "C108_W18_preflight",
        "start_utc": start_utc,
        "end_utc": end_utc,
        "actual_elapsed_s": round(elapsed_s, 3),
        "is_24h_soak": elapsed_s >= 86400.0,
        "events_sent": seq,
        "accepted": gh["accepted_total"],
        "duplicates": gh["duplicates_total"],
        "dropped": gh["dropped_backpressure_total"],
        "clock_skew_flagged": gh.get("clock_skew_events_total", 0),
        "out_of_order_flagged": gh.get("out_of_order_events_total", 0),
        "late_ooo_injected": late_ooo_injected,
        "malformed_rejected": malformed_rejected,
        "tenant_isolation_rejected": tenant_isolation_rejected,
        "exact_event_reconciliation": reconciled,
        "sqlite_rows": rows,
        "sqlite_chain_ok": chain_ok,
        "sqlite_chain_msg": chain_msg,
        "throughput_events_per_s": round(seq / max(elapsed_s, 1e-9), 2),
        "p50_ms": round(float(np.percentile(arr, 50)), 3),
        "p95_ms": round(float(np.percentile(arr, 95)), 3),
        "p99_ms": round(float(np.percentile(arr, 99)), 3),
        "steady_p50_ms": round(float(np.percentile(steady, 50)), 3),
        "steady_p95_ms": round(float(np.percentile(steady, 95)), 3),
        "steady_p99_ms": round(float(np.percentile(steady, 99)), 3),
        "rss_start_mb": round(rss0, 2),
        "rss_peak_mb": round(rss_peak, 2),
        "rss_end_mb": round(rss_end, 2),
        "rss_delta_mb": round(rss_end - rss0, 2),
        "disk_free_start_gib": round(disk_start_gib, 2),
        "disk_free_end_gib": round(disk_end_gib, 2),
        "cpu_time_s": round(cpu_s, 3),
        "slos": slos,
        "all_slos_passed": all(slos.values()),
        "timeseries_snapshots": samples,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "timeseries_snapshots"}, indent=2))
    return 0 if report["all_slos_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
