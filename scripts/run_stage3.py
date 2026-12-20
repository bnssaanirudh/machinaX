"""CLI to run Stage III trustworthy diagnostic research suite (C21-C32) and emit Gate G3."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

from machinasense.models.stage3_runner import run_stage3_pipeline


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--split-manifest", type=Path, default=None)
    parser.add_argument("--target-len", type=int, default=60)
    parser.add_argument("--epochs", type=int, default=12)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--gate-out", type=Path, default=None)
    args = parser.parse_args(argv)

    summary = run_stage3_pipeline(
        args.data_dir,
        args.output_dir,
        split_manifest_path=args.split_manifest,
        target_len=args.target_len,
        epochs=args.epochs,
        seed=args.seed,
    )
    print(
        json.dumps(
            {
                "dataset_id": summary["dataset_id"],
                "acquisition_type": summary["acquisition_type"],
                "fusion_clean": {
                    k: {
                        "params": v["param_count"],
                        "f1": round(v["clean_test_mean_macro_f1"], 4),
                        "cov": round(v["selective_test_calibrated"]["coverage"], 3),
                        "acc_err": v["selective_test_calibrated"]["accepted_exact_error_rate"],
                        "aurc": round(v["selective_test_calibrated"]["aurc"], 4),
                    }
                    for k, v in summary["fusion_comparators"].items()
                },
                "all_missing_abstain": {
                    m: v["must_abstain_count"]
                    for m, v in summary["corruption_results"]["all_missing"]["models"].items()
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
            "gate": "G3",
            "tickets": [f"C{i:02d}" for i in range(21, 33)],
            "status": "PASS" if is_real else "PARTIAL",
            "dataset_id": summary["dataset_id"],
            "acquisition_type": summary["acquisition_type"],
            "git_sha": git_sha,
            "seed": args.seed,
            "split_hash": summary["split_hash"],
            "summary_sha256": summary.get("summary_sha256", ""),
            "fusion_clean_f1": {
                k: v["clean_test_mean_macro_f1"] for k, v in summary["fusion_comparators"].items()
            },
            "note": "Single seed reported here; 3-seed matched benchmark matrix executed in Stage VI (C54).",
        }
        (args.gate_out / "G3.json").write_text(json.dumps(gate, indent=2) + "\n", encoding="utf-8")
        lines = [
            f"# Gate G3 (Trustworthy Diagnostic Research) — Status: **{gate['status']}**",
            "",
            f"- **Dataset:** `{gate['dataset_id']}` (`{gate['acquisition_type']}`)",
            f"- **Split SHA-256:** `{gate['split_hash']}`",
            "",
            "## Fusion Comparators (Matched Budget, Clean Test)",
            "",
            "| Mode | Params | Clean Macro-F1 | Coverage | Accepted Err | AURC | Latency p50 (ms) |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
        for mode, v in summary["fusion_comparators"].items():
            sel = v["selective_test_calibrated"]
            err_s = f"{sel['accepted_exact_error_rate']:.4f}" if sel["accepted_exact_error_rate"] is not None else "n/a"
            lines.append(
                f"| `{mode}` | {v['param_count']} | {v['clean_test_mean_macro_f1']:.4f} | "
                f"{sel['coverage']:.3f} | {err_s} | {sel['aurc']:.4f} | {v['cpu_batch1_latency_ms_p50']:.3f} |"
            )
        (args.gate_out / "G3.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
