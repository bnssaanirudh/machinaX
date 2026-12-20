"""Default ASGI entrypoint preferring verified immutable LocalModelRegistry bundle (C18, C45, C88)."""

from __future__ import annotations

import json
from pathlib import Path

import torch

from machinasense.calibration.selective import SelectivePolicy
from machinasense.calibration.temperature import TemperatureCalibrator
from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_CLASS_MAP
from machinasense.features.preprocess import ChannelScaler
from machinasense.features.quality import ChannelQualityBounds, QualityMonitor
from machinasense.hashing import sha256_file
from machinasense.models.cnn1d import CompactCNN1D
from machinasense.serving.api import LoadedModelState, create_app
from machinasense.storage.model_registry import LocalModelRegistry


def _load_from_registry(reg_root: Path) -> LoadedModelState | None:
    if not (reg_root / "registry_state.json").is_file():
        return None
    reg = LocalModelRegistry(reg_root)
    bundle = reg.active_bundle()  # verifies ModelBundle digest & every file SHA-256!
    if bundle is None:
        return None
    bdir = reg.bundle_dir(bundle.model_id, bundle.model_version)
    mdl = CompactCNN1D(len(HYDRAULIC_CHANNEL_ORDER), HYDRAULIC_CLASS_MAP, hidden_dim=48)
    state = torch.load(bdir / "best.pt", map_location="cpu", weights_only=False)
    mdl.load_state_dict(state["model_state"])
    scaler = ChannelScaler.from_dict(json.loads((bdir / "scaler.json").read_text(encoding="utf-8")))
    cal_d = json.loads((bdir / "calibration.json").read_text(encoding="utf-8"))
    cal = TemperatureCalibrator(cal_d["temperatures"], version=cal_d["version"])
    ps = cal_d["selective_policy"]
    pol = SelectivePolicy(
        min_confidence=ps["min_confidence"],
        min_mean_valid_fraction=ps["min_mean_valid_fraction"],
        max_flagged_channels_ratio=ps["max_flagged_channels_ratio"],
        version=ps["version"],
    )
    qmon = None
    qb_path = bdir / "quality_bounds.json"
    if qb_path.is_file():
        qb = json.loads(qb_path.read_text(encoding="utf-8"))
        bounds = {
            ch: ChannelQualityBounds(
                low=float(d["low"]),
                high=float(d["high"]),
                sat_low=float(d["sat_low"]),
                sat_high=float(d["sat_high"]),
                min_std=float(d["min_std"]),
            )
            for ch, d in qb.items()
        }
        qmon = QualityMonitor(HYDRAULIC_CHANNEL_ORDER, bounds)
    return LoadedModelState(
        f"{bundle.model_id}@{bundle.model_version}",
        sha256_file(bdir / "best.pt"),
        mdl,
        scaler,
        target_len=120,
        calibrator=cal,
        policy=pol,
        quality_monitor=qmon,
        acquisition_type=bundle.acquisition_type.value,
    )


def _build_default_app():
    torch.set_num_threads(1)  # prevent multi-thread allocator arena bloat in worker threads
    models: dict[str, LoadedModelState] = {}
    reg_state = _load_from_registry(Path("artifacts/registry"))
    if reg_state is not None:
        models[reg_state.model_id] = reg_state
    else:
        ckpt = Path("artifacts/runs/stage2_uci447_seed42/checkpoints/cnn1d_seed42/best.pt")
        scaler_p = Path("artifacts/runs/stage2_uci447_seed42/checkpoints/cnn1d_seed42/scaler.json")
        if ckpt.is_file() and scaler_p.is_file():
            mdl = CompactCNN1D(len(HYDRAULIC_CHANNEL_ORDER), HYDRAULIC_CLASS_MAP, hidden_dim=48)
            state = torch.load(ckpt, map_location="cpu", weights_only=False)
            mdl.load_state_dict(state["model_state"])
            scaler = ChannelScaler.from_dict(json.loads(scaler_p.read_text(encoding="utf-8")))
            models["cnn1d_uci447_seed42"] = LoadedModelState(
                "cnn1d_uci447_seed42",
                sha256_file(ckpt),
                mdl,
                scaler,
                target_len=120,
                acquisition_type="real_lab_rig",
            )
        else:
            # Explicit untrained demo fallback ONLY for container health smoke — clearly flagged!
            mdl = CompactCNN1D(len(HYDRAULIC_CHANNEL_ORDER), HYDRAULIC_CLASS_MAP, hidden_dim=24)
            scaler = ChannelScaler(
                channel_order=HYDRAULIC_CHANNEL_ORDER,
                means={ch: 0.0 for ch in HYDRAULIC_CHANNEL_ORDER},
                stds={ch: 1.0 for ch in HYDRAULIC_CHANNEL_ORDER},
                fitted_on_ids_hash="0" * 64,
            )
            models["untrained_demo_smoke"] = LoadedModelState(
                "untrained_demo_smoke",
                "untrained_demo_only",
                mdl,
                scaler,
                target_len=60,
                acquisition_type="synthetic_fixture",
            )
    return create_app(models=models, auth_mode="local_only")


app = _build_default_app()
