"""Verify an uninterrupted synthetic application run against its SQLite evidence."""

import argparse
import json
import math
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from machinasense.schemas import PredictionRecord


def inspect_run(root: Path) -> dict:
    rows = [json.loads(line) for line in (root / "heartbeats.jsonl").read_text().splitlines()]
    if not rows:
        raise ValueError("No heartbeats")
    previous = 0.0
    last_wall = None
    digests = set()
    for number, row in enumerate(rows, 1):
        elapsed = float(row["elapsed_s"])
        wall = datetime.fromisoformat(row["utc"])
        if not math.isfinite(elapsed) or not 0 < elapsed - previous <= 180:
            raise ValueError("Elapsed heartbeat gap")
        if last_wall is not None and not 0 < (wall - last_wall).total_seconds() <= 180:
            raise ValueError("Wall clock heartbeat gap")
        if (
            row["completed_cycles"] != number
            or row["telemetry_count"] != number * 136
            or row["db_ok"] is not True
        ):
            raise ValueError("Invalid cycle, event count or database status")
        digests.add(row["record_digest"])
        last_wall, previous = wall, elapsed
    if len(digests) != len(rows):
        raise ValueError("Repeated diagnostic digest")
    result = dict(cycles=len(rows), events=rows[-1]["telemetry_count"], elapsed_s=previous)
    summary = root / "summary.json"
    if not summary.exists():
        age = (datetime.now(UTC) - last_wall).total_seconds()
        return dict(result, status="IN_PROGRESS" if 0 <= age <= 180 else "INTERRUPTED")
    s = json.loads(summary.read_text())
    if s["failures"] or s["error"] or not s["db_integrity_ok"]:
        raise ValueError("Runner reported failure")
    duration = s["elapsed_s"]
    start = datetime.fromisoformat(s["started_at"])
    end = datetime.fromisoformat(s["ended_at"])
    if not 0 <= duration - previous <= 180 or abs((end - start).total_seconds() - duration) > 5:
        raise ValueError("Inconsistent end time")
    if abs((last_wall - start).total_seconds() - previous) > 5:
        raise ValueError("Heartbeat timestamps disagree with run summary")
    if s["completed_cycles"] != len(rows) or s["telemetry_count"] != result["events"]:
        raise ValueError("Summary count mismatch")
    with closing(
        sqlite3.connect((root / "soak.db").resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Database failed integrity check")
        if (
            db.execute("SELECT COUNT(*) FROM telemetry_points WHERE sequence >= 500000").fetchone()[
                0
            ]
            != result["events"]
        ):
            raise ValueError("Raw telemetry count mismatch")
        actual = []
        for digest, payload in db.execute("SELECT record_digest,record_json FROM diagnostics"):
            rec = PredictionRecord.model_validate_json(payload)
            if not digest or rec.compute_digest() != digest:
                raise ValueError("Stored prediction digest mismatch")
            actual.append(digest)
        if len(actual) != len(rows) or set(actual) != digests:
            raise ValueError("Diagnostic evidence mismatch")
    if s["is_24h_application_soak"]:
        config = json.loads((root / "run.json").read_text())
        if not (
            duration >= config["duration_s"] >= 86400
            and len(rows) >= 1440
            and 0 < config["interval_s"] <= 60
            and (end - start).total_seconds() >= 86400
        ):
            raise ValueError("Insufficient 24-hour evidence")
        return dict(result, status="PASS_24H")
    return dict(result, status="SHORT_RUN")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    report = inspect_run(parser.parse_args().directory)
    print(json.dumps(report))
    raise SystemExit(0 if report["status"] == "PASS_24H" else 1)
