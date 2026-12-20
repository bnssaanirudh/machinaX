"""Second-process CLI to verify artifact SHA-256 hashes and independently recompute metrics."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from machinasense.evaluation.independent_audit import (
    verify_hash_manifest,
    verify_stage1_directory,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage1-dir", type=Path, default=None)
    parser.add_argument("--hash-manifest", type=Path, default=None)
    args = parser.parse_args(argv)

    if args.stage1_dir is not None:
        report = verify_stage1_directory(args.stage1_dir)
        print(json.dumps(report, indent=2))
        return 0 if report["ok"] else 1
    if args.hash_manifest is not None:
        report = verify_hash_manifest(args.hash_manifest)
        print(json.dumps(report, indent=2))
        return 0 if report["ok"] else 1
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
