"""Local CI parity runner validating .github/workflows/ci.yml and running all local checks (C59)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import yaml


def main() -> int:
    ci_path = Path(".github/workflows/ci.yml")
    wf = yaml.safe_load(ci_path.read_text(encoding="utf-8"))
    assert "jobs" in wf and "verify" in wf["jobs"], "Invalid CI workflow schema"

    py = sys.executable
    steps = [
        ("ruff", [py, "-m", "ruff", "check", "src", "tests", "scripts", "app"]),
        ("mypy", [py, "-m", "mypy", "src/machinasense"]),
        ("register_validate", [py, "scripts/register_tool.py", "validate"]),
        ("pytest_offline", [py, "-m", "pytest", "-m", "not real_data and not network", "-q"]),
        (
            "evidence_verify_fixture",
            [
                py,
                "-c",
                (
                    "import subprocess, sys, tempfile; from pathlib import Path; "
                    "from machinasense.data.hydraulic_download import build_hydraulic_fixture; "
                    "from machinasense.data.stage1_runner import run_stage1_pipeline; "
                    "td=tempfile.TemporaryDirectory(); root=Path(td.name); "
                    "fx,_=build_hydraulic_fixture(root/'fix', n_cycles=60, seed=7, rate_scale=0.1); "
                    "run_stage1_pipeline(fx, root/'run', block_size=10, guard_gap=1, seed=7); "
                    "rc=subprocess.call([sys.executable, 'scripts/verify_evidence.py', '--stage1-dir', str(root/'run')]); "
                    "td.cleanup(); raise SystemExit(rc)"
                ),
            ],
        ),
        ("pip_audit", [py, "-m", "pip_audit", "--local", "--skip-editable"]),
    ]
    results = []
    all_ok = True
    for name, cmd in steps:
        proc = subprocess.run(cmd, capture_output=True, text=True)
        ok = proc.returncode == 0
        if not ok:
            all_ok = False
        results.append(
            {
                "step": name,
                "exit_code": proc.returncode,
                "ok": ok,
                "stdout_tail": proc.stdout.strip().splitlines()[-3:],
                "stderr_tail": proc.stderr.strip().splitlines()[-3:],
            }
        )
    report = {
        "scope": "local_ci_parity_NOT_remote_github_actions",
        "workflow_yaml_valid": True,
        "all_passed": all_ok,
        "steps": results,
    }
    out = Path("artifacts/benchmarks/local_ci_report.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
