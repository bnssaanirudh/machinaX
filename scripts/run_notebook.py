"""Execute a Jupyter notebook via nbclient into a separate output directory (never overwriting raw evidence)."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

import nbformat
from nbclient import NotebookClient


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("notebook", type=Path)
    parser.add_argument("--mode", choices=["fixture", "full"], default="fixture")
    parser.add_argument("--out-dir", type=Path, default=Path("artifacts/notebooks"))
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args(argv)

    os.environ["MACHINASENSE_MODE"] = args.mode
    nb = nbformat.read(args.notebook, as_version=4)
    client = NotebookClient(nb, timeout=args.timeout, kernel_name="python3")
    client.execute(cwd=str(Path.cwd()))

    args.out_dir.mkdir(parents=True, exist_ok=True)
    out_path = args.out_dir / f"{args.notebook.stem}.{args.mode}.executed.ipynb"
    nbformat.write(nb, out_path)
    print(f"Executed {args.notebook} [{args.mode}] -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
