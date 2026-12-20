"""CLI for fetching datasets with SHA-256 provenance manifests or generating offline fixtures."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from machinasense.data.hydraulic_download import (
    build_hydraulic_fixture,
    download_hydraulic_dataset,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MachinaSense-X dataset fetcher / fixture builder")
    parser.add_argument(
        "--dataset",
        choices=["uci_hydraulic_447", "fixture_hydraulic"],
        required=True,
    )
    parser.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    parser.add_argument("--fixture-dir", type=Path, default=Path("data/fixtures/hydraulic"))
    parser.add_argument("--n-cycles", type=int, default=120)
    parser.add_argument("--rate-scale", type=float, default=0.1)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)

    if args.dataset == "fixture_hydraulic":
        out_dir, manifest = build_hydraulic_fixture(
            args.fixture_dir,
            n_cycles=args.n_cycles,
            seed=args.seed,
            rate_scale=args.rate_scale,
        )
        print(
            json.dumps(
                {
                    "status": "OK",
                    "dataset_id": manifest.source_id,
                    "acquisition_type": manifest.acquisition_type.value,
                    "path": str(out_dir),
                    "n_samples": manifest.n_samples,
                    "manifest_digest": manifest.digest(),
                },
                indent=2,
            )
        )
        return 0

    if args.dataset == "uci_hydraulic_447":
        data_root, manifest = download_hydraulic_dataset(args.raw_dir, force=args.force)
        print(
            json.dumps(
                {
                    "status": "OK",
                    "dataset_id": manifest.source_id,
                    "acquisition_type": manifest.acquisition_type.value,
                    "path": str(data_root),
                    "n_samples": manifest.n_samples,
                    "manifest_digest": manifest.digest(),
                },
                indent=2,
            )
        )
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
