"""Lightweight CLI entrypoint for MachinaSense-X verification."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from machinasense import __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="machinasense-verify")
    parser.add_argument("--version", action="store_true", help="Print package version.")
    parser.add_argument(
        "--check-register",
        type=Path,
        default=None,
        help="Validate a task_register.json file.",
    )
    args = parser.parse_args(argv)
    if args.version:
        print(__version__)
        return 0
    if args.check_register is not None:
        data = json.loads(args.check_register.read_text(encoding="utf-8"))
        tasks = data.get("tasks", [])
        ids = [t["id"] for t in tasks]
        if len(ids) != len(set(ids)):
            raise SystemExit("Duplicate ticket IDs detected.")
        print(f"OK: {len(tasks)} unique tickets verified.")
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
