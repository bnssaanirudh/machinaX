"""Phase XV ONNX export, parity verification, dynamic INT8 & FP32 latency/accuracy audit (C141, C142)."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import numpy as np
import onnx
import onnxruntime as ort
import torch
import torch.nn as nn
from onnxruntime.quantization import QuantType, quantize_dynamic
from sklearn.metrics import f1_score

from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_CLASS_MAP
from machinasense.features.preprocess import ChannelScaler
from machinasense.models.cnn1d import CompactCNN1D
from machinasense.models.tensor_adapter import antialias_resample_1d

COMPS = list(HYDRAULIC_CLASS_MAP.keys())


class _CNNOnnxWrapper(nn.Module):
    def __init__(self, model: CompactCNN1D) -> None:
        super().__init__()
        self.model = model

    def forward(self, x: torch.Tensor, mask: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
        out = self.model(x, mask)
        return tuple(out[c] for c in COMPS)  # type: ignore[return-value]


def _bench_ort(sess: ort.InferenceSession, x: np.ndarray, m: np.ndarray, warmup: int = 20, iters: int = 200) -> dict[str, float]:
    feed = {"x": x, "mask": m}
    for _ in range(warmup):
        sess.run(None, feed)
    lats = []
    t0_all = time.perf_counter()
    for _ in range(iters):
        t0 = time.perf_counter()
        sess.run(None, feed)
        lats.append((time.perf_counter() - t0) * 1000.0)
    tot = max(1e-9, time.perf_counter() - t0_all)
    arr = np.asarray(lats, dtype=np.float64)
    return {
        "p50_ms": round(float(np.percentile(arr, 50)), 4),
        "p95_ms": round(float(np.percentile(arr, 95)), 4),
        "p99_ms": round(float(np.percentile(arr, 99)), 4),
        "throughput_samples_per_s": round(float(iters / tot), 1),
    }


def _eval_preds(outputs: list[np.ndarray], Y_te: list[np.ndarray]) -> float:
    return float(np.mean([f1_score(Y_te[i], np.argmax(outputs[i], axis=1), average="macro", zero_division=0) for i in range(len(COMPS))]))


def main() -> int:
    torch.set_num_threads(1)
    bdir = Path("artifacts/registry/bundles/cnn1d_uci447__1.1.0")
    out_dir = Path("artifacts/export")
    out_dir.mkdir(parents=True, exist_ok=True)
    onnx_fp32 = out_dir / "cnn1d_uci447_fp32.onnx"
    onnx_int8 = out_dir / "cnn1d_uci447_int8.onnx"

    mdl = CompactCNN1D(len(HYDRAULIC_CHANNEL_ORDER), HYDRAULIC_CLASS_MAP, hidden_dim=48)
    mdl.load_state_dict(torch.load(bdir / "best.pt", map_location="cpu", weights_only=False)["model_state"])
    mdl.eval()
    scaler = ChannelScaler.from_dict(json.loads((bdir / "scaler.json").read_text(encoding="utf-8")))

    wrap = _CNNOnnxWrapper(mdl).eval()
    x_dummy = torch.randn(1, len(HYDRAULIC_CHANNEL_ORDER), 120)
    m_dummy = torch.ones(1, len(HYDRAULIC_CHANNEL_ORDER), 120, dtype=torch.bool)
    torch.onnx.export(
        wrap,
        (x_dummy, m_dummy),
        str(onnx_fp32),
        input_names=["x", "mask"],
        output_names=COMPS,
        dynamic_axes={"x": {0: "batch"}, "mask": {0: "batch"}, **{c: {0: "batch"} for c in COMPS}},
        opset_version=17,
        dynamo=False,
    )
    onnx.checker.check_model(onnx.load(str(onnx_fp32)))

    print("[ONNX] Exported FP32 model; running dynamic INT8...", flush=True)
    # Dynamic INT8 quantization (MatMul/Gemm/Linear)
    quant_status = "OK"
    try:
        quantize_dynamic(str(onnx_fp32), str(onnx_int8), weight_type=QuantType.QInt8)
    except Exception as exc:
        quant_status = f"SKIPPED:{exc}"
    print(f"[ONNX] Quant status={quant_status}; loading real UCI 447 test cycles...", flush=True)

    # Load real UCI 447 held-out test split
    cache = np.load("data/raw/uci_hydraulic_447/parsed_cache.npz")
    split = json.loads(Path("artifacts/runs/stage1_uci447_seed42/split_manifest.json").read_text(encoding="utf-8"))
    prof = np.loadtxt("data/raw/uci_hydraulic_447/extracted/profile.txt", dtype=np.int64)
    te_idx = [int(s.rsplit("_c", 1)[1]) for s in split["test_ids"]]
    X_te = np.zeros((len(te_idx), len(HYDRAULIC_CHANNEL_ORDER), 120), dtype=np.float32)
    M_te = np.zeros((len(te_idx), len(HYDRAULIC_CHANNEL_ORDER), 120), dtype=bool)
    for ci, ch in enumerate(HYDRAULIC_CHANNEL_ORDER):
        mu, sd = scaler.means[ch], scaler.stds[ch]
        ch_arr = cache[f"x_{ch}"]
        ch_msk = cache[f"m_{ch}"]
        for k, r in enumerate(te_idx):
            msk = ch_msk[r]
            sc = np.where(msk, (ch_arr[r] - mu) / sd, 0.0).astype(np.float32)
            rx, rm = antialias_resample_1d(sc, msk, 120)
            X_te[k, ci] = rx
            M_te[k, ci] = rm
    Y_te = [
        np.asarray([{int(v): i for i, v in enumerate(HYDRAULIC_CLASS_MAP[c])}[int(prof[r, j])] for r in te_idx], dtype=np.int64)
        for j, c in enumerate(COMPS)
    ]

    with torch.no_grad():
        pt_out = [t.numpy() for t in wrap(torch.from_numpy(X_te), torch.from_numpy(M_te))]
    pt_f1 = _eval_preds(pt_out, Y_te)

    # PyTorch FP32 batch-1 timing
    xt1, mt1 = torch.from_numpy(X_te[:1]), torch.from_numpy(M_te[:1])
    for _ in range(20):
        with torch.no_grad():
            _ = wrap(xt1, mt1)
    pt_lats = []
    t0_all = time.perf_counter()
    for _ in range(200):
        t0 = time.perf_counter()
        with torch.no_grad():
            _ = wrap(xt1, mt1)
        pt_lats.append((time.perf_counter() - t0) * 1000.0)
    pt_arr = np.asarray(pt_lats)
    pt_bench = {
        "p50_ms": round(float(np.percentile(pt_arr, 50)), 4),
        "p95_ms": round(float(np.percentile(pt_arr, 95)), 4),
        "p99_ms": round(float(np.percentile(pt_arr, 99)), 4),
        "throughput_samples_per_s": round(200.0 / max(1e-9, time.perf_counter() - t0_all), 1),
    }

    so = ort.SessionOptions()
    so.intra_op_num_threads = 1
    so.inter_op_num_threads = 1
    so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    print("[ONNX] Benchmarking ORT FP32...", flush=True)
    sess_fp32 = ort.InferenceSession(str(onnx_fp32), so, providers=["CPUExecutionProvider"])
    ort_out = sess_fp32.run(None, {"x": X_te, "mask": M_te})
    max_diff_fp32 = max(float(np.max(np.abs(a - b))) for a, b in zip(pt_out, ort_out, strict=True))
    top1_agree_fp32 = all(bool(np.array_equal(np.argmax(a, axis=1), np.argmax(b, axis=1))) for a, b in zip(pt_out, ort_out, strict=True))
    ort_f1 = _eval_preds(ort_out, Y_te)
    ort_bench = _bench_ort(sess_fp32, X_te[:1], M_te[:1])

    # Missing-sensor parity test
    miss_m = np.zeros_like(M_te[:2])
    miss_x = np.zeros_like(X_te[:2])
    with torch.no_grad():
        pt_miss = [t.numpy() for t in wrap(torch.from_numpy(miss_x), torch.from_numpy(miss_m))]
    ort_miss = sess_fp32.run(None, {"x": miss_x, "mask": miss_m})
    miss_max_diff = max(float(np.max(np.abs(a - b))) for a, b in zip(pt_miss, ort_miss, strict=True))

    int8_info: dict[str, Any] = {"status": quant_status}
    if quant_status == "OK" and onnx_int8.is_file():
        print("[ONNX] Benchmarking ORT INT8...", flush=True)
        sess_i8 = ort.InferenceSession(str(onnx_int8), so, providers=["CPUExecutionProvider"])
        i8_out = sess_i8.run(None, {"x": X_te, "mask": M_te})
        int8_info = {
            "status": "OK",
            "size_kb": round(os.path.getsize(onnx_int8) / 1024.0, 2),
            "macro_f1": round(_eval_preds(i8_out, Y_te), 4),
            "max_abs_diff_vs_fp32": round(max(float(np.max(np.abs(a - b))) for a, b in zip(pt_out, i8_out, strict=True)), 6),
            "top1_agreement": all(bool(np.array_equal(np.argmax(a, axis=1), np.argmax(b, axis=1))) for a, b in zip(pt_out, i8_out, strict=True)),
            **_bench_ort(sess_i8, X_te[:1], M_te[:1]),
        }

    report = {
        "ticket": "C141_C142",
        "model_id": "cnn1d_uci447@1.1.0",
        "test_cycles": len(te_idx),
        "pytorch_fp32": {"size_kb": round(os.path.getsize(bdir / "best.pt") / 1024.0, 2), "macro_f1": round(pt_f1, 4), **pt_bench},
        "onnx_fp32": {
            "size_kb": round(os.path.getsize(onnx_fp32) / 1024.0, 2),
            "macro_f1": round(ort_f1, 4),
            "max_abs_diff_vs_pytorch": round(max_diff_fp32, 7),
            "missing_mask_max_abs_diff": round(miss_max_diff, 7),
            "top1_agreement": top1_agree_fp32,
            **ort_bench,
        },
        "onnx_dynamic_int8": int8_info,
        "fp16_cpu_note": "FP16 skipped on x86_64 CPU without AVX512-FP16; typically slower or unsupported vs FP32.",
        "selected_format": "onnx_fp32" if ort_bench["p50_ms"] <= pt_bench["p50_ms"] and top1_agree_fp32 else "pytorch_fp32",
    }
    rep_p = Path("artifacts/benchmarks/phase15_onnx_benchmark.json")
    rep_p.parent.mkdir(parents=True, exist_ok=True)
    rep_p.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if top1_agree_fp32 and max_diff_fp32 < 1e-4 else 1


if __name__ == "__main__":
    raise SystemExit(main())
