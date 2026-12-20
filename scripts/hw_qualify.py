"""Run Phase XI hardware qualification benchmark distinguishing host/emulation from physical targets (C107)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import torch

from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_CLASS_MAP
from machinasense.edge.hardware_qual import benchmark_callable_batch1, detect_hardware_profile
from machinasense.models.cnn1d import CompactCNN1D


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", choices=("rpi_arm64", "jetson", "industrial_x86"), default="industrial_x86")
    ap.add_argument("--out", type=Path, default=Path("artifacts/benchmarks/phase11_hw_qual_host.json"))
    args = ap.parse_args(argv)

    torch.set_num_threads(1)
    profile = detect_hardware_profile(declared_target=args.target)
    ckpt = Path("artifacts/registry/bundles/cnn1d_uci447__1.1.0/best.pt")
    mdl = CompactCNN1D(len(HYDRAULIC_CHANNEL_ORDER), HYDRAULIC_CLASS_MAP, hidden_dim=48)
    if ckpt.is_file():
        mdl.load_state_dict(torch.load(ckpt, map_location="cpu", weights_only=False)["model_state"])
    mdl.eval()
    x = torch.randn(1, len(HYDRAULIC_CHANNEL_ORDER), 120)
    m = torch.ones(1, len(HYDRAULIC_CHANNEL_ORDER), 120, dtype=torch.bool)

    def step() -> None:
        with torch.no_grad():
            _ = mdl(x, m)

    res = benchmark_callable_batch1(step, warmup=20, iters=200, profile=profile)
    res["model_weights_loaded"] = ckpt.is_file()
    res["declared_target"] = args.target
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(res, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
