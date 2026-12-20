"""CPU batch-1 latency, RSS, size, TorchScript export parity, and dynamic INT8 check (C50, C85, C86, C87)."""

from __future__ import annotations

import json
import os
import platform
import time
from pathlib import Path
from typing import Any

import numpy as np
import psutil
import torch

from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_CLASS_MAP
from machinasense.models.cnn1d import CompactCNN1D


def _measure_fn(fn, warmup: int = 15, reps: int = 100) -> dict[str, float]:
    for _ in range(warmup):
        _ = fn()
    lats: list[float] = []
    t_all = time.perf_counter()
    for _ in range(reps):
        t0 = time.perf_counter()
        _ = fn()
        lats.append((time.perf_counter() - t0) * 1000.0)
    total_s = time.perf_counter() - t_all
    arr = np.asarray(lats, dtype=np.float64)
    return {
        "p50_ms": float(np.percentile(arr, 50)),
        "p95_ms": float(np.percentile(arr, 95)),
        "p99_ms": float(np.percentile(arr, 99)),
        "mean_ms": float(np.mean(arr)),
        "throughput_samples_per_s": float(reps / max(total_s, 1e-9)),
    }


def run_cpu_edge_benchmark(
    out_path: Path,
    *,
    checkpoint_path: Path | None = None,
    target_len: int = 120,
    warmup: int = 15,
    reps: int = 100,
) -> dict[str, Any]:
    torch.set_num_threads(1)
    proc = psutil.Process(os.getpid())
    rss_before = float(proc.memory_info().rss / (1024 * 1024))

    model = CompactCNN1D(len(HYDRAULIC_CHANNEL_ORDER), HYDRAULIC_CLASS_MAP, hidden_dim=48)
    ckpt_used = "untrained_architecture_benchmark"
    if checkpoint_path is not None and checkpoint_path.is_file():
        ck = torch.load(checkpoint_path, map_location="cpu", weights_only=False)
        model.load_state_dict(ck["model_state"])
        ckpt_used = str(checkpoint_path)
    model.eval()

    x = torch.randn(1, len(HYDRAULIC_CHANNEL_ORDER), target_len)
    m = torch.ones(1, len(HYDRAULIC_CHANNEL_ORDER), target_len, dtype=torch.bool)

    with torch.no_grad():
        fp32_out = model(x, m)
        fp32_stats = _measure_fn(lambda: model(x, m), warmup=warmup, reps=reps)

    # Save state size
    tmp_dir = out_path.parent
    tmp_dir.mkdir(parents=True, exist_ok=True)
    fp32_file = tmp_dir / "_tmp_fp32.pt"
    torch.save(model.state_dict(), fp32_file)
    fp32_kb = float(fp32_file.stat().st_size / 1024.0)
    fp32_file.unlink(missing_ok=True)

    # PyTorch 2.x export parity check via torch.export (with note on removed torch.jit.trace in 2.16+) (C85)
    ts_result: dict[str, Any]
    try:
        class _Wrapper(torch.nn.Module):
            def __init__(self, inner: CompactCNN1D) -> None:
                super().__init__()
                self.inner = inner

            def forward(self, xx: torch.Tensor, mm: torch.Tensor) -> tuple[torch.Tensor, ...]:
                d = self.inner(xx, mm)
                return tuple(d[c] for c in self.inner.components)

        wrapped = _Wrapper(model).eval()
        ep = torch.export.export(wrapped, (x, m))
        exp_mod = ep.module()
        ep_file = tmp_dir / "_tmp_exported.pt2"
        torch.export.save(ep, ep_file)
        ep_kb = float(ep_file.stat().st_size / 1024.0)
        ep_loaded = torch.export.load(ep_file).module()
        ep_file.unlink(missing_ok=True)
        with torch.no_grad():
            ts_out = ep_loaded(x, m)
            max_abs_diff = max(
                float(torch.max(torch.abs(fp32_out[c] - ts_out[i])).item())
                for i, c in enumerate(model.components)
            )
            ts_stats = _measure_fn(lambda: exp_mod(x, m), warmup=warmup, reps=reps)
        ts_result = {
            "status": "OK",
            "format": "torch.export.pt2",
            "max_abs_diff_vs_fp32": max_abs_diff,
            "parity_pass_1e5": bool(max_abs_diff < 1e-5),
            "size_kb": ep_kb,
            **ts_stats,
        }
    except Exception as exc:
        ts_result = {"status": "FAILED", "format": "torch.export.pt2", "error": str(exc)}

    # Dynamic INT8 quantization comparison on Linear layers (C86)
    int8_result: dict[str, Any]
    try:
        q_model = torch.ao.quantization.quantize_dynamic(
            model, {torch.nn.Linear}, dtype=torch.qint8
        )
        q_model.eval()
        with torch.no_grad():
            q_out = q_model(x, m)
            max_q_diff = max(
                float(torch.max(torch.abs(fp32_out[c] - q_out[c])).item())
                for c in model.components
            )
            pred_agree = all(
                int(torch.argmax(fp32_out[c], dim=-1).item())
                == int(torch.argmax(q_out[c], dim=-1).item())
                for c in model.components
            )
            q_stats = _measure_fn(lambda: q_model(x, m), warmup=warmup, reps=reps)
        int8_result = {
            "status": "OK",
            "note": "Dynamic INT8 on Linear layers only; retain FP32 if latency does not improve or parity drifts.",
            "max_abs_diff_vs_fp32": max_q_diff,
            "top1_agreement": pred_agree,
            **q_stats,
        }
    except Exception as exc:
        int8_result = {"status": "UNAVAILABLE", "error": str(exc)}

    rss_after = float(proc.memory_info().rss / (1024 * 1024))
    report = {
        "benchmark_scope": "local_host_cpu_only_not_external_edge_device",
        "checkpoint": ckpt_used,
        "hardware": {
            "platform": platform.platform(),
            "processor": platform.processor(),
            "logical_cpus": os.cpu_count(),
            "torch_threads": 1,
            "torch_version": torch.__version__,
        },
        "target_len": target_len,
        "param_count": model.count_parameters(),
        "fp32_size_kb": fp32_kb,
        "warmup_iters": warmup,
        "timed_iters": reps,
        "rss_before_mb": rss_before,
        "rss_after_mb": rss_after,
        "fp32": fp32_stats,
        "torchscript": ts_result,
        "dynamic_int8": int8_result,
        "edge_device_qualification": "BLOCKED_NO_EXTERNAL_TARGET_DEVICE",
    }
    out_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report
