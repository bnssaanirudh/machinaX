"""The application soak must not pass on incomplete or corrupted evidence."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from scripts.run_rc4_application_soak import run
from scripts.verify_application_soak import inspect_run


def test_check_soak_evidence(tmp_path: Path) -> None:
    directory = tmp_path / "evidence"
    run(12.0, 2.0, directory)
    report = inspect_run(directory)
    assert report["status"] == "SHORT_RUN"
    summary = directory / "summary.json"
    original = summary.read_text()
    changed = json.loads(original)
    changed["is_24h_application_soak"] = True
    summary.write_text(json.dumps(changed))
    with pytest.raises(ValueError, match="Insufficient"):
        inspect_run(directory)
    summary.write_text(original)
    with closing(sqlite3.connect(directory / "soak.db")) as conn:
        conn.execute("UPDATE diagnostics SET record_digest='invalid'")
        conn.commit()
    with pytest.raises(ValueError, match="digest mismatch"):
        inspect_run(directory)


def test_heartbeat_gap(tmp_path: Path) -> None:
    row = dict(utc="2026-01-01T00:00:00+00:00", elapsed_s=181)
    (tmp_path / "heartbeats.jsonl").write_text(json.dumps(row))
    with pytest.raises(ValueError, match="gap"):
        inspect_run(tmp_path)
