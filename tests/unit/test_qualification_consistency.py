"""Consistency tests for task register, gate totals, qualification profiles, and evidence digests (W03, W04)."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import yaml


def test_register_and_gate_counts_consistent() -> None:
    reg = json.loads(Path("docs/task_register.json").read_text(encoding="utf-8"))
    tasks = reg["tasks"]
    assert len(tasks) in (150, 160, 170, 180, 200, 210, 220, 228)
    c100 = [t for t in tasks if int(t["id"][1:]) <= 100]
    c150 = [t for t in tasks if int(t["id"][1:]) <= 150]
    assert len(c100) == 100 and len(c150) == 150
    c100_counts = dict(Counter(t["status"] for t in c100))
    c150_counts = dict(Counter(t["status"] for t in c150))

    g10 = json.loads(Path("artifacts/gates/G10.json").read_text(encoding="utf-8"))
    assert sum(g10["register_counts"].values()) == 100, f"G10 must report C01-C100 (100), got {g10['register_counts']}"
    assert g10["register_counts"] == c100_counts
    assert "NASA" not in " ".join(g10.get("explicitly_not_qualified", [])), "Stale NASA hash blocker in G10!"

    g15 = json.loads(Path("artifacts/gates/G15.json").read_text(encoding="utf-8"))
    for k, v in c150_counts.items():
        assert g15["register_counts"].get(k) == v, f"G15 count mismatch on {k}"
    if len(tasks) >= 160:
        g16 = json.loads(Path("artifacts/gates/G16.json").read_text(encoding="utf-8"))
        c160_counts = dict(Counter(t["status"] for t in tasks if int(t["id"][1:]) <= 160))
        for k, v in c160_counts.items():
            assert g16["register_counts_c01_c160"].get(k) == v, f"G16 count mismatch on {k}"
    if len(tasks) >= 170:
        g17 = json.loads(Path("artifacts/gates/G17.json").read_text(encoding="utf-8"))
        c170_counts = dict(Counter(t["status"] for t in tasks if int(t["id"][1:]) <= 170))
        for k, v in c170_counts.items():
            assert g17["register_counts_c01_c170"].get(k) == v, f"G17 count mismatch on {k}"
    if len(tasks) >= 180:
        g18 = json.loads(Path("artifacts/gates/G18.json").read_text(encoding="utf-8"))
        c180_counts = dict(Counter(t["status"] for t in tasks if int(t["id"][1:]) <= 180))
        for k, v in c180_counts.items():
            assert g18["register_counts_c01_c180"].get(k) == v, f"G18 count mismatch on {k}"
    if len(tasks) >= 200:
        g19 = json.loads(Path("artifacts/gates/G19.json").read_text(encoding="utf-8"))
        c200_counts = dict(Counter(t["status"] for t in tasks if int(t["id"][1:]) <= 200))
        for k, v in c200_counts.items():
            assert g19["register_counts_c01_c200"].get(k) == v, f"G19 count mismatch on {k}"
    if len(tasks) >= 210:
        g20 = json.loads(Path("artifacts/gates/G20.json").read_text(encoding="utf-8"))
        c210_counts = dict(Counter(t["status"] for t in tasks if int(t["id"][1:]) <= 210))
        for k, v in c210_counts.items():
            assert g20["register_counts_c01_c210"].get(k) == v, f"G20 count mismatch on {k}"
    if len(tasks) >= 220:
        g21 = json.loads(Path("artifacts/gates/G21.json").read_text(encoding="utf-8"))
        c220_counts = dict(Counter(t["status"] for t in tasks if int(t["id"][1:]) <= 220))
        for k, v in c220_counts.items():
            assert g21["register_counts_c01_c220"].get(k) == v, f"G21 count mismatch on {k}"
    if len(tasks) == 228:
        g22 = json.loads(Path("artifacts/gates/G22.json").read_text(encoding="utf-8"))
        c228_counts = dict(Counter(t["status"] for t in tasks))
        for k, v in c228_counts.items():
            assert g22["register_counts_c01_c228"].get(k) == v, f"G22 count mismatch on {k}"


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
