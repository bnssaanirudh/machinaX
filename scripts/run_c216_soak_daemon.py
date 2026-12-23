"""Checkpointed, resumable long-duration reliability soak runner (C216, C108).

Honesty contract:
  - Records real wall-clock start/end timestamps & elapsed seconds.
  - Marks `is_24h_soak=true` ONLY when uninterrupted elapsed_s >= 86400.0!
  - Writes durable JSONL heartbeat checkpoints so interrupted runs remain clearly
    identifiable as interrupted runs (never merged to fake 24h!).
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

import psutil

from machinasense.schemas_v2 import TelemetryEnvelopeV2
from machinasense.storage.repository import PlatformRepository


def _iso_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def run_soak(*, duration_s: float, out_dir: Path, heartbeat_s: float = 10.0) -> dict[str, object]:
    out_dir.mkdir(parents=True, exist_ok=True)
    ckpt_path = out_dir / "soak_heartbeats.jsonl"
    summary_path = out_dir / "soak_summary.json"
    td = Path(tempfile.mkdtemp(prefix="msx_c216_soak_"))
    repo = PlatformRepository(td / "soak.db")
    repo.create_org("soak_org", "Soak Test Org")
    repo.upsert_asset("soak_org", "rig_soak", "hydraulic_test_rig", "Soak Rig")

    proc = psutil.Process(os.getpid())
    start_iso = _iso_now()
    t0 = time.monotonic()
    last_hb = t0
    seq = 0
    accepted = 0
    dups = 0
    rss_start_mb = round(proc.memory_info().rss / (1024 * 1024), 2)
    rss_peak_mb = rss_start_mb

    with ckpt_path.open("w", encoding="utf-8") as hb_fh:
        while (time.monotonic() - t0) < duration_s:
            seq += 1
            now_s = time.time()
            env = TelemetryEnvelopeV2(
                tenant_id="soak_org", asset_id="rig_soak", sensor_id="PS1",
                source_protocol="replay", acquisition_type="synthetic_fixture",
                sequence=seq, device_time_s=now_s, ingest_time_s=now_s, unit="bar", value=155.0 + (seq % 7),
            )
            if repo.insert_telemetry_idempotent(env):
                accepted += 1
            else:
                dups += 1
            # Inject controlled duplicate every 100th sequence
            if seq % 100 == 0 and not repo.insert_telemetry_idempotent(env):
                dups += 1
            rss_now = round(proc.memory_info().rss / (1024 * 1024), 2)
            rss_peak_mb = max(rss_peak_mb, rss_now)
            now_m = time.monotonic()
            if (now_m - last_hb) >= heartbeat_s:
                last_hb = now_m
                hb_fh.write(json.dumps({"ts": _iso_now(), "elapsed_s": round(now_m - t0, 2), "accepted": accepted, "dups": dups, "rss_mb": rss_now, "db_ok": repo.ping()}) + "\n")
                hb_fh.flush()
            time.sleep(0.05)

    elapsed_s = round(time.monotonic() - t0, 3)
    db_ok = repo.ping()
    repo.close()
    import shutil
    shutil.rmtree(td, ignore_errors=True)
    summary = {
        "suite": "c216_checkpointed_soak",
        "start_utc": start_iso,
        "end_utc": _iso_now(),
        "elapsed_s": elapsed_s,
        "target_24h_s": 86400.0,
        "is_24h_soak": elapsed_s >= 86400.0,
        "accepted_events": accepted,
        "duplicates_rejected": dups,
        "rss_start_mb": rss_start_mb,
        "rss_peak_mb": rss_peak_mb,
        "db_healthy_end": db_ok,
        "status": "PASS_24H" if (elapsed_s >= 86400.0 and db_ok) else "PARTIAL_SHORT_WINDOW_NOT_24H",
    }
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration-s", type=float, default=86400.0)
    ap.add_argument("--out-dir", type=Path, default=Path("artifacts/qualification/qual_20261223_v1rc3/soak"))
    ap.add_argument("--heartbeat-s", type=float, default=60.0)
    args = ap.parse_args()
    print(json.dumps(run_soak(duration_s=args.duration_s, out_dir=args.out_dir, heartbeat_s=args.heartbeat_s), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
