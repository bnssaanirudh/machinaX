"""Z01 consistency guard ensuring 100-ticket (G10) and 150-ticket (G15) counts never drift."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path


def test_register_counts_match_g10_and_g15() -> None:
    reg = json.loads(Path("docs/task_register.json").read_text(encoding="utf-8"))
    tasks = reg["tasks"]
    assert len(tasks) in (150, 160, 170, 180, 200, 210, 220, 228)

    c100 = Counter(t["status"] for t in tasks if int(t["id"][1:]) <= 100)
    c150 = Counter(t["status"] for t in tasks if int(t["id"][1:]) <= 150)

    g10 = json.loads(Path("artifacts/gates/G10.json").read_text(encoding="utf-8"))
    g15 = json.loads(Path("artifacts/gates/G15.json").read_text(encoding="utf-8"))

    for st in ("DONE", "PARTIAL", "BLOCKED"):
        assert g10["register_counts"][st] == c100.get(st, 0), f"G10 {st} mismatch"
        assert g15["register_counts"][st] == c150.get(st, 0), f"G15 {st} mismatch"
    assert g15["register_counts"]["TOTAL"] == 150
    assert g10["git_sha"] == "66a3065"
    assert "50803014419" in g15["verified_live_services_ci"]
    assert "50803014697" in g15["verified_standard_ci"]
