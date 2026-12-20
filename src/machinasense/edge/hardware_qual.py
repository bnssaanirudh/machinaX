"""Hardware qualification framework distinguishing host/emulation from physical edge devices (C107)."""

from __future__ import annotations

import os
import platform
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
import torch


@dataclass(frozen=True)
class HostHardwareProfile:
    platform: str
    machine: str
    processor: str
    logical_cpus: int
    ram_total_mb: float | None
    python_version: str
    torch_version: str
    cuda_available: bool
    is_jetson: bool
    is_raspberry_pi: bool
    measurement_class: str  # "physical_target_device" or "host_or_emulation"
    thermal_c: float | None
    power_w: float | None


def _read_linux_ram_mb() -> float | None:
    p = Path("/proc/meminfo")
    if not p.is_file():
        return None
    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        if line.startswith("MemTotal:"):
            parts = line.split()
            return round(int(parts[1]) / 1024.0, 1)
    return None


def _read_thermal_c() -> float | None:
    tz = Path("/sys/class/thermal/thermal_zone0/temp")
    if not tz.is_file():
        return None
    try:
        return round(float(tz.read_text(encoding="utf-8").strip()) / 1000.0, 2)
    except ValueError:
        return None


def detect_hardware_profile(*, declared_target: str = "industrial_x86") -> HostHardwareProfile:
    machine = platform.machine().lower()
    model_file = Path("/proc/device-tree/model")
    dt_model = model_file.read_text(encoding="utf-8", errors="ignore").lower() if model_file.is_file() else ""
    is_rpi = "raspberry pi" in dt_model
    is_jetson = ("jetson" in dt_model) or Path("/etc/nv_tegra_release").is_file()
    ram_mb = _read_linux_ram_mb()
    if ram_mb is None:
        try:
            import ctypes

            class _MemStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MemStatus()
            stat.dwLength = ctypes.sizeof(_MemStatus)
            windll = getattr(ctypes, "windll", None)
            if windll is not None and windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                ram_mb = round(stat.ullTotalPhys / (1024.0 * 1024.0), 1)
        except Exception:
            ram_mb = None

    matches_target = (
        (declared_target == "rpi_arm64" and is_rpi and "aarch64" in machine)
        or (declared_target == "jetson" and is_jetson)
        or (declared_target == "industrial_x86" and machine in {"x86_64", "amd64"} and os.name == "posix")
    )
    measurement_class = "physical_target_device" if matches_target else "host_or_emulation"
    return HostHardwareProfile(
        platform=platform.platform(),
        machine=machine,
        processor=platform.processor() or "unknown",
        logical_cpus=os.cpu_count() or 1,
        ram_total_mb=ram_mb,
        python_version=platform.python_version(),
        torch_version=torch.__version__,
        cuda_available=bool(torch.cuda.is_available()),
        is_jetson=is_jetson,
        is_raspberry_pi=is_rpi,
        measurement_class=measurement_class,
        thermal_c=_read_thermal_c(),
        power_w=None,  # requires hardware power meter / tegrastats
    )


def benchmark_callable_batch1(
    fn: Any,
    *,
    warmup: int = 20,
    iters: int = 100,
    profile: HostHardwareProfile,
) -> dict[str, Any]:
    for _ in range(warmup):
        fn()
    lat_ms = []
    t_total0 = time.perf_counter()
    for _ in range(iters):
        t0 = time.perf_counter()
        fn()
        lat_ms.append((time.perf_counter() - t0) * 1000.0)
    total_s = max(1e-9, time.perf_counter() - t_total0)
    arr = np.asarray(lat_ms, dtype=np.float64)
    return {
        "hardware": asdict(profile),
        "warmup": warmup,
        "iters": iters,
        "p50_ms": float(np.percentile(arr, 50)),
        "p95_ms": float(np.percentile(arr, 95)),
        "p99_ms": float(np.percentile(arr, 99)),
        "mean_ms": float(np.mean(arr)),
        "throughput_samples_per_s": float(iters / total_s),
        "disclaimer": (
            "Measured on local host/emulation — NOT physical ARM64/Jetson/PLC qualification."
            if profile.measurement_class != "physical_target_device"
            else "Measured on matching target platform; power_w requires external meter if null."
        ),
    }
