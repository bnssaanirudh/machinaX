"""CLI to execute Stage I (C05-C08) and emit Gate G1 JSON/Markdown artifacts."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from machinasense.data.stage1_runner import run_stage1_pipeline
from machinasense.hashing import sha256_file


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--block-size", type=int, default=20)
    parser.add_argument("--guard-gap", type=int, default=2)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--gate-out", type=Path, default=None)
    parser.add_argument("--create-fixture-if-missing", action="store_true")
    args = parser.parse_args(argv)

    summary = run_stage1_pipeline(
        args.data_dir,
        args.output_dir,
        block_size=args.block_size,
        guard_gap=args.guard_gap,
        seed=args.seed,
        create_fixture_if_missing=args.create_fixture_if_missing,
    )
    print(
        json.dumps(
            {
                "dataset_id": summary["dataset_id"],
                "acquisition_type": summary["acquisition_type"],
                "split_hash": summary["split_hash"],
                "test_mean_macro_f1": {
                    m: round(v["splits"]["test"]["mean_macro_f1"], 4)
                    for m, v in summary["baselines"].items()
                },
            },
            indent=2,
        )
    )

    if args.gate_out is not None:
        args.gate_out.mkdir(parents=True, exist_ok=True)
        try:
            git_sha = subprocess.check_output(
                ["git", "rev-parse", "--short", "HEAD"], text=True, stderr=subprocess.DEVNULL
            ).strip()
        except (subprocess.CalledProcessError, FileNotFoundError):
            git_sha = "uncommitted"
        is_real = summary["acquisition_type"] == "real_lab_rig"
        gate = {
            "gate": "G1",
            "tickets": [f"C{i:02d}" for i in range(1, 11)],
            "status": "PASS" if is_real else "PARTIAL",
            "acquisition_type": summary["acquisition_type"],
            "dataset_id": summary["dataset_id"],
            "git_sha": git_sha,
            "python": sys.version.split()[0],
            "seed": args.seed,
            "split_hash": summary["split_hash"],
            "summary_path": str(args.output_dir / "stage1_summary.json"),
            "summary_sha256": sha256_file(args.output_dir / "stage1_summary.json"),
            "unresolved_blockers": [] if is_real else ["Real UCI hydraulic 447 data not yet verified in this run."],
            "test_mean_macro_f1": {
                m: v["splits"]["test"]["mean_macro_f1"] for m, v in summary["baselines"].items()
            },
        }
        (args.gate_out / "G1.json").write_text(json.dumps(gate, indent=2) + "\n", encoding="utf-8")
        md = [
            f"# Gate G1 Report — Status: **{gate['status']}**",
            "",
            f"- **Dataset:** `{gate['dataset_id']}` (`{gate['acquisition_type']}`)",
            f"- **Split SHA-256:** `{gate['split_hash']}`",
            f"- **Seed:** {gate['seed']} | **Python:** {gate['python']}",
            f"- **Summary SHA-256:** `{gate['summary_sha256']}`",
            "",
            "## Held-Out Test Classical Baselines (mean macro-F1 across 4 components)",
            "",
            "| Model | Test mean macro-F1 | Exact multi-comp acc |",
            "|---|---:|---:|",
        ]
        for m, v in summary["baselines"].items():
            t = v["splits"]["test"]
            md.append(f"| `{m}` | {t['mean_macro_f1']:.4f} | {t['exact_multicomponent_accuracy']:.4f} |")
        if gate["unresolved_blockers"]:
            md.extend(["", "## Blockers", ""] + [f"- {b}" for b in gate["unresolved_blockers"]])
        (args.gate_out / "G1.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
