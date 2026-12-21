# Edge Software Package & Offline Agent Guide (F18 / C87 / C107)

> **Qualification Boundary:** Verified on **Windows 11 x86_64 host CPU (`host_or_emulation`)** only. This package is **NOT** qualified on physical Raspberry Pi ARM64, NVIDIA Jetson, Linux IPC, or plant PLC hardware.

## 1. Selected Model Format (`C141` / `C142`)
- **Active Artifact:** `cnn1d_uci447@1.1.0` exported to **`onnx_fp32`** (`178.72 KB`, `macro_f1 = 0.7616`, max diff vs PyTorch `7.6e-6`, missing-mask diff `2e-6`, host CPU batch-1 `p50 = 0.3689 ms`, `p95 = 0.9568 ms`, `p99 = 1.1318 ms`, `2,184.9 samples/s`).
- **Rejected Format:** `onnx_dynamic_int8` (`64.34 KB`, `p50 = 2.8996 ms` — **`7.9×` slower** on x86_64 CPU, `max_abs_diff = 0.450`, `top1_agreement = false`). Retain `onnx_fp32`!
- **All-Missing Safety:** Verified deterministic finite logits & `UNKNOWN` abstention on both PyTorch and ONNX Runtime (`tests/integration/test_w40_w42_edge.py`).

## 2. Offline-First Agent (`src/machinasense/edge/offline_agent.py`)
- WAL-backed local SQLite queue persists telemetry/advisory records during network outages.
- Idempotent replay/sync on reconnect with zero duplicates (verified under simulated restart + flaky upload in `test_w40_w42_edge.py`).
- Strictly read-only (`actuation_enabled=false`).

## 3. Target Device Qualification Commands (`F19` — Run on Actual Target)
```bash
# 1. Install minimal locked edge runtime on target ARM64 / Jetson / Linux IPC
python3.12 -m venv .venv && .venv/bin/pip install -e ".[export,industrial]"

# 2. Verify ONNX FP32 parity & missing-sensor UNKNOWN abstention
.venv/bin/python -m pytest tests/integration/test_w40_w42_edge.py -q

# 3. Record actual device benchmark (automatically tags host_or_emulation vs target_device)
.venv/bin/python scripts/hw_qualify.py --profile rpi_arm64 --out artifacts/benchmarks/hw_qual_rpi_arm64.json
# Other profiles: jetson_orin, industrial_x86_ipc

# 4. Run sustained preflight (15 min -> 1h -> dedicated 24h soak)
.venv/bin/python scripts/run_w18_preflight.py --duration-s 900 --out artifacts/qualification/soak_900s.json
.venv/bin/python scripts/run_w18_preflight.py --duration-s 86400 --out artifacts/qualification/soak_24h.json
```
