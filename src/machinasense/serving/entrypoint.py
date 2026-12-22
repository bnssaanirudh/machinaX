"""Default ASGI entrypoint reusing unified DiagnosticService (C18, C45, C88, C151)."""

from __future__ import annotations

from pathlib import Path

import torch

from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_CLASS_MAP
from machinasense.features.preprocess import ChannelScaler
from machinasense.models.cnn1d import CompactCNN1D
from machinasense.serving.api import create_app
from machinasense.serving.diagnostic_service import (
    LoadedModelState,
    load_fallback_checkpoint_state,
    load_verified_bundle_from_registry,
)


def _build_default_app():
    torch.set_num_threads(1)
    models: dict[str, LoadedModelState] = {}
    st = load_verified_bundle_from_registry(Path("artifacts/registry")) or load_fallback_checkpoint_state()
    if st is not None:
        models[st.model_id] = st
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
