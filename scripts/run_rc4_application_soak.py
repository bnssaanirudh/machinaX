"""Bounded local application soak: real API/DB/model execution with synthetic telemetry.

This is not plant or hardware qualification. An interrupted run is never counted as 24h.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import secrets
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psutil
from fastapi.testclient import TestClient

from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNELS
from machinasense.schemas import PredictionRecord
from machinasense.serving.platform_api import create_platform_app


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def run(duration_s: float, interval_s: float, out: Path) -> None:
    if not all(math.isfinite(x) and x > 0 for x in (duration_s,interval_s)):
        raise ValueError("Duration and interval must be finite and positive")
    if os.environ.get("MACHINASENSE_DATABASE_URL"):
        raise RuntimeError("Remove MACHINASENSE_DATABASE_URL for the local SQLite soak")
    if not __debug__:
        raise RuntimeError("Soak checks require Python assertions enabled")
    out.mkdir(parents=True, exist_ok=False)
    db = out / "soak.db"
    password = secrets.token_urlsafe(24)
    secret = secrets.token_urlsafe(32)
    client: TestClient | None = None
    app: Any = None
    start = time.monotonic()
    start_utc = utc_now()
    epoch = time.time() - 60.0
    completed = failures = telemetry_count = 0
    timings: list[float] = []
    peak_rss = 0.0
    proc = psutil.Process()
    error: str | None = None
    last_tick = start
    max_gap = min(180.0, max(interval_s * 3, interval_s + 30))
    (out / "run.json").write_text(json.dumps(dict(started_at=start_utc, duration_s=duration_s, interval_s=interval_s, max_gap_s=max_gap)),encoding="utf-8")

    def boot() -> tuple[Any, TestClient, dict[str, str]]:
        instance = create_platform_app(
            db_path=db, environment="local", jwt_secret=secret, seed_demo_tenant=True,
            demo_admin_password=password, rate_limit_per_min=1000,
        )
        c = TestClient(instance)
        response = c.post("/v2/auth/login", json={
            "tenant_id": "demo_org", "username": "demo_admin", "password": password,
        })
        response.raise_for_status()
        return instance, c, {"Authorization": f"Bearer {response.json()['access_token']}"}

    try:
        app, client, headers = boot()
        login_at = time.monotonic()
        with (out / "heartbeats.jsonl").open("w", encoding="utf-8") as log:
            while time.monotonic() - start < duration_s:
                t0 = time.monotonic()
                if completed and t0 - last_tick > max_gap:
                    raise RuntimeError("Soak heartbeat gap exceeds continuity limit (host sleep/interruption)")
                last_tick = t0
                if t0 - login_at >= 600:
                    response = client.post("/v2/auth/login", json={
                        "tenant_id": "demo_org", "username": "demo_admin", "password": password,
                    })
                    response.raise_for_status()
                    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
                    login_at = time.monotonic()
                cycle_idx = completed
                # Explicit synthetic timestamps let short preflights exercise full cycle assembly.
                cycle_start = epoch + cycle_idx * 61.0
                envelopes = [
                    {
                        "tenant_id": "demo_org", "asset_id": "hyd_rig_01", "sensor_id": channel,
                        "source_protocol": "simulated", "acquisition_type": "synthetic_fixture",
                        "sequence": 500000 + cycle_idx * 8 + j,
                        "device_time_s": cycle_start + j * (60.0 / 7.0),
                        "ingest_time_s": cycle_start + j * (60.0 / 7.0),
                        "unit": spec.unit, "value": None if cycle_idx % 10 == 0 else float(j+1),
                        "quality_flags": ["MISSING"] if cycle_idx % 10 == 0 else [],
                    }
                    for channel, spec in HYDRAULIC_CHANNELS.items() for j in range(8)
                ]
                batch = {"envelopes": envelopes, "run_inference": True, "sample_id": f"soak_{cycle_idx}"}
                response = client.post("/v2/telemetry/batch", json=batch, headers=headers)
                response.raise_for_status()
                body = response.json()
                assert body["inserted"] == len(envelopes) and body["rejected"] == 0
                result = body["pipeline"]
                assert result["status"] == "DIAGNOSED", result
                rec = PredictionRecord.model_validate(result["diagnostic"]["record"])
                assert rec.evidence["synthetic_or_demo"] and rec.evidence["window_assembly"]["meets_60s_contract"]
                if cycle_idx % 10 == 0:
                    assert rec.abstain
                retry = client.post("/v2/telemetry/batch", json=batch, headers=headers)
                retry.raise_for_status()
                retry_body = retry.json()
                assert retry_body["inserted"] == 0
                assert retry_body["duplicates"] + retry_body["rejected"] == len(envelopes)
                assert retry_body["pipeline"]["status"] == "INSUFFICIENT_WINDOW"
                telemetry_count += len(envelopes)
                completed += 1
                timings.append((time.monotonic()-t0)*1000)
                rss = proc.memory_info().rss / 1024**2
                peak_rss = max(peak_rss, rss)
                assert app.state.repo.ping()
                if completed % 10 == 0:
                    assert app.state.repo.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                log.write(json.dumps({
                    "utc": utc_now(), "elapsed_s": round(time.monotonic()-start, 3),
                    "completed_cycles": completed, "telemetry_count": telemetry_count,
                    "cycle_latency_ms": timings[-1], "rss_mb": rss, "cpu_percent": proc.cpu_percent(),
                    "record_digest": rec.record_digest, "db_ok": True,
                })+"\n")
                log.flush()
                # Periodically reopen the actual app against the same durable DB.
                if completed % 60 == 0:
                    client.close()
                    app.state.repo.close()
                    client = None
                    app = None
                    app, client, headers = boot()
                    login_at = time.monotonic()
                wait = min(interval_s - (time.monotonic()-t0), duration_s-(time.monotonic()-start))
                if wait > 0:
                    time.sleep(wait)
    except BaseException as exc:
        failures += 1
        error = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        elapsed = time.monotonic()-start
        if completed and time.monotonic() - last_tick > max_gap and error is None:
            failures += 1
            error = "Heartbeat continuity limit exceeded before shutdown"
        db_ok = False
        if app is not None:
            db_ok = app.state.repo.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            if client is not None:
                client.close()
            app.state.repo.close()
        ordered = sorted(timings)
        (out / "summary.json").write_text(json.dumps({
            "started_at": start_utc, "ended_at": utc_now(), "duration_requested_s": duration_s,
            "elapsed_s": round(elapsed, 3), "is_24h_application_soak": duration_s >= 86400 and elapsed >= duration_s and interval_s <= 60 and failures == 0 and db_ok and completed >= 1440,
            "completed_cycles": completed, "telemetry_count": telemetry_count, "failures": failures,
            "db_integrity_ok": db_ok, "peak_rss_mb": peak_rss, "error": error,
            "p50_cycle_latency_ms": ordered[len(ordered)//2] if ordered else None,
            "p95_cycle_latency_ms": ordered[min(len(ordered)-1, int(len(ordered)*0.95))] if ordered else None,
            "scope": "local TestClient app + real model inference + SQLite, synthetic telemetry only",
        }, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--duration-s", type=float, default=86400)
    parser.add_argument("--interval-s", type=float, default=60)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.duration_s <= 0 or args.interval_s <= 0:
        parser.error("duration and interval must be positive")
    run(args.duration_s, args.interval_s, args.out)
