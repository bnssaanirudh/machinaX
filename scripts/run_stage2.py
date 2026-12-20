"""CLI to run Stage II deep MVP (C11-C17) and emit Gate G2 JSON/Markdown report."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from machinasense.hashing import sha256_file
from machinasense.models.stage2_runner import run_stage2_pipeline


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--split-manifest", type=Path, default=None)
    parser.add_argument("--block-size", type=int, default=20)
    parser.add_argument("--guard-gap", type=int, default=2)
    parser.add_argument("--target-len", type=int, default=120)
    parser.add_argument("--epochs", type=int, default=20)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--gate-out", type=Path, default=None)
    parser.add_argument("--stage1-summary", type=Path, default=None)
    args = parser.parse_args(argv)

    summary = run_stage2_pipeline(
        args.data_dir,
        args.output_dir,
        split_manifest_path=args.split_manifest,
        block_size=args.block_size,
        guard_gap=args.guard_gap,
        target_len=args.target_len,
        epochs=args.epochs,
        batch_size=args.batch_size,
        seed=args.seed,
    )
    print(
        json.dumps(
            {
                "dataset_id": summary["dataset_id"],
                "acquisition_type": summary["acquisition_type"],
                "split_hash": summary["split_hash"],
                "models": {
                    k: {
                        "params": v["param_count"],
                        "best_epoch": v["best_epoch"],
                        "test_mean_macro_f1": round(v["test_metrics"]["mean_macro_f1"], 4),
                        "test_exact_acc": round(v["test_metrics"]["exact_multicomponent_accuracy"], 4),
                        "latency_p50_ms": round(v["cpu_batch1_latency_ms_p50"], 3),
                    }
                    for k, v in summary["models"].items()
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
        baseline_scores = {}
        if args.stage1_summary and args.stage1_summary.is_file():
            s1 = json.loads(args.stage1_summary.read_text(encoding="utf-8"))
            baseline_scores = {
                m: v["splits"]["test"]["mean_macro_f1"] for m, v in s1["baselines"].items()
            }
        is_real = summary["acquisition_type"] == "real_lab_rig"
        gate = {
            "gate": "G2",
            "tickets": [f"C{i:02d}" for i in range(11, 21)],
            "status": "PASS" if is_real else "PARTIAL",
            "acquisition_type": summary["acquisition_type"],
            "dataset_id": summary["dataset_id"],
            "git_sha": git_sha,
            "python": sys.version.split()[0],
            "seed": args.seed,
            "split_hash": summary["split_hash"],
            "summary_sha256": sha256_file(args.output_dir / "stage2_summary.json"),
            "deep_test_mean_macro_f1": {
                k: v["test_metrics"]["mean_macro_f1"] for k, v in summary["models"].items()
            },
            "classical_test_mean_macro_f1": baseline_scores,
            "note": "Neural superiority over classical baselines is NOT required to declare a working MVP.",
        }
        (args.gate_out / "G2.json").write_text(json.dumps(gate, indent=2) + "\n", encoding="utf-8")
        lines = [
            f"# Gate G2 (MVP) Report — Status: **{gate['status']}**",
            "",
            f"- **Dataset:** `{gate['dataset_id']}` (`{gate['acquisition_type']}`)",
            f"- **Split SHA-256:** `{gate['split_hash']}`",
            f"- **Summary SHA-256:** `{gate['summary_sha256']}`",
            "",
            "## Neural MVP vs Classical Baselines (Same Frozen Blocked Split)",
            "",
            "| Model | Family | Params | Test Mean Macro-F1 | Test Exact Acc | CPU Batch-1 p50 (ms) |",
            "|---|---|---:|---:|---:|---:|",
        ]
        for m, score in baseline_scores.items():
            lines.append(f"| `{m}` | classical | - | {score:.4f} | - | - |")
        for k, v in summary["models"].items():
            lines.append(
                f"| `{k}` | deep | {v['param_count']} | {v['test_metrics']['mean_macro_f1']:.4f} | "
                f"{v['test_metrics']['exact_multicomponent_accuracy']:.4f} | "
                f"{v['cpu_batch1_latency_ms_p50']:.3f} |"
            )
        (args.gate_out / "G2.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
