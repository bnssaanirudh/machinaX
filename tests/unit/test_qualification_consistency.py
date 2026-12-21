"""Consistency tests for task register, gate totals, qualification profiles, and evidence digests (W03, W04)."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import yaml


def test_register_and_gate_counts_consistent() -> None:
    reg = json.loads(Path("docs/task_register.json").read_text(encoding="utf-8"))
    tasks = reg["tasks"]
    assert len(tasks) == 150
    c100 = [t for t in tasks if int(t["id"][1:]) <= 100]
    assert len(c100) == 100
    c100_counts = dict(Counter(t["status"] for t in c100))
    c150_counts = dict(Counter(t["status"] for t in tasks))

    g10 = json.loads(Path("artifacts/gates/G10.json").read_text(encoding="utf-8"))
    assert sum(g10["register_counts"].values()) == 100, f"G10 must report C01-C100 (100), got {g10['register_counts']}"
    assert g10["register_counts"] == c100_counts
    assert "NASA" not in " ".join(g10.get("explicitly_not_qualified", [])), "Stale NASA hash blocker in G10!"

    g15 = json.loads(Path("artifacts/gates/G15.json").read_text(encoding="utf-8"))
    for k, v in c150_counts.items():
        assert g15["register_counts"].get(k) == v, f"G15 count mismatch on {k}"


def test_qualification_profiles_fail_closed_schema() -> None:
    cfg = yaml.safe_load(Path("configs/qualification_profiles.yaml").read_text(encoding="utf-8"))
    profs = cfg["profiles"]
    for name in ("offline", "live_local_service", "dedicated_host_soak", "physical_device", "authorized_staging"):
        assert name in profs
        assert isinstance(profs[name]["timeout_s"], int) and profs[name]["timeout_s"] > 0
        assert isinstance(profs[name]["blocker_codes"], list)
    assert profs["dedicated_host_soak"]["min_elapsed_s"] == 86400
    assert profs["authorized_staging"]["requires_cloud_auth"] is True
    assert profs["physical_device"]["requires_hardware"] is True
