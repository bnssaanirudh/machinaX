"""CLI runner executing Stage VI matrix (3 seeds), Stage VII extensions, and Stage VIII reliability."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from machinasense.evaluation.independent_audit import (
    verify_matrix_directory,
    verify_stage2_directory,
)
from machinasense.hashing import sha256_file
from machinasense.models.stage6_benchmark import run_benchmark_matrix
from machinasense.models.stage7_advanced_runner import run_stage7_pipeline
from machinasense.robustness.stage8_reliability_runner import run_stage8_pipeline


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--stage",
        choices=["verify2", "matrix", "stage7", "stage8"],
        required=True,
    )
    parser.add_argument("--data-dir", type=Path, default=Path("data/raw/uci_hydraulic_447/extracted"))
    parser.add_argument(
        "--split-manifest",
        type=Path,
        default=Path("artifacts/runs/stage1_uci447_seed42/split_manifest.json"),
    )
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--epochs", type=int, default=12)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)

    if args.stage == "verify2":
        rep = verify_stage2_directory(args.output_dir)
        print(json.dumps(rep, indent=2))
        return 0 if rep["ok"] else 1

    if args.stage == "matrix":
        proto_hash = sha256_file(Path("docs/EXPERIMENT_PROTOCOL.md"))
        summary = run_benchmark_matrix(
            args.data_dir,
            args.split_manifest,
            args.output_dir,
            seeds=(17, 42, 88),
            target_len=60,
            deep_epochs=args.epochs,
            protocol_hash=proto_hash,
        )
        ver = verify_matrix_directory(args.output_dir)
        print(
            json.dumps(
                {
                    "ok": ver["ok"],
                    "verified_files": ver["verified_prediction_files"],
                    "models": {
                        k: f"{v['macro_f1_mean']:.4f} +/- {v['macro_f1_std']:.4f}"
                        for k, v in summary["models_aggregated"].items()
                    },
                    "negative_controls": summary["negative_controls"],
                    "paired_ci_overlaps_zero": {
                        k: v.get("overlaps_zero") for k, v in summary["paired_block_bootstrap"].items()
                    },
                },
                indent=2,
            )
        )
        return 0 if ver["ok"] else 1

    if args.stage == "stage7":
        s7 = run_stage7_pipeline(
            args.data_dir,
            args.split_manifest,
            args.output_dir,
            seed=args.seed,
            epochs=args.epochs,
        )
        print(
            json.dumps(
                {
                    "summary_sha256": s7["summary_sha256"],
                    "C61_real_status": s7["C61_external_corpus"]["real_corpus_availability"]["status"],
                    "C62_multirate": s7["C62_multirate_comparison"],
                    "C63_ssl": s7["C63_ssl_pretraining"],
                    "C64_label_eff": s7["C64_label_efficiency"],
                    "C66_graph": s7["C66_sensor_graph"],
                    "C68_ema": s7["C68_temporal_consistency"],
                },
                indent=2,
            )
        )
        return 0

    if args.stage == "stage8":
        s8 = run_stage8_pipeline(
            args.data_dir,
            args.split_manifest,
            args.output_dir,
            seed=args.seed,
        )
        print(
            json.dumps(
                {
                    "summary_sha256": s8["summary_sha256"],
                    "all_red_team_safe": s8["all_red_team_safe"],
                    "fsm_all_5_states": s8["C74_fsm"]["all_5_states_reached"],
                    "shift_detector": s8["C73_shift_detector"],
                },
                indent=2,
            )
        )
        return 0 if s8["all_red_team_safe"] else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
