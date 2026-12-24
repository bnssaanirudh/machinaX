"""Shared diagnostic inference & occlusion attribution service (C151, C157).

Reused identically by FastAPI v1 (/v1/diagnose, /v1/models) and v2 (/v2/diagnose, /v2/models,
telemetry-to-inference pipeline, and occlusion attribution). Never fabricates outputs when no
verified model bundle is available.
"""

from __future__ import annotations

import json
import logging
import math
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import torch

from machinasense.calibration.selective import SelectivePolicy
from machinasense.calibration.temperature import TemperatureCalibrator, softmax_np
from machinasense.data.hydraulic_spec import (
    HYDRAULIC_CHANNEL_ORDER,
    HYDRAULIC_CHANNELS,
    HYDRAULIC_CLASS_MAP,
)
from machinasense.features.preprocess import ChannelScaler
from machinasense.features.quality import ChannelQualityBounds, QualityMonitor
from machinasense.hashing import sha256_bytes, sha256_canonical, sha256_file
from machinasense.models.cnn1d import CompactCNN1D
from machinasense.models.tabular_ensemble import (
    CalibratedHybridEnsemble,
    NativeXGBMultiHead,
    PureJsonLinearModel,
    extract_rich_238_features_arrays,
)
from machinasense.models.tensor_adapter import antialias_resample_1d
from machinasense.schemas import KNOWN_DATASET_IDS, PredictionRecord
from machinasense.storage.model_registry import CorruptBundleError, LocalModelRegistry

logger = logging.getLogger("machinasense.diagnostic_service")


class ModelUnavailableError(RuntimeError):
    """Raised explicitly when no verified diagnostic model bundle is available."""


class UnknownModelError(KeyError):
    """Raised when a requested model_id is not registered."""


class DiagnosticInputError(ValueError):
    """Raised for invalid diagnostic channel/mask shapes."""


def _utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class LoadedModelState:
    def __init__(
        self,
        model_id: str,
        model_hash: str,
        model: torch.nn.Module | None,
        scaler: ChannelScaler,
        target_len: int,
        calibrator: TemperatureCalibrator | None = None,
        policy: SelectivePolicy | None = None,
        quality_monitor: QualityMonitor | None = None,
        acquisition_type: str = "real_lab_rig",
        supported_asset_types: tuple[str, ...] = ("hydraulic_test_rig",),
        *,
        model_kind: str = "cnn1d",
        bundle_digest: str = "",
        xgb_model: NativeXGBMultiHead | None = None,
        ensemble_model: CalibratedHybridEnsemble | None = None,
    ) -> None:
        self.model_id = model_id
        self.model_hash = model_hash
        self.model = model
        self.model_kind = model_kind
        self.bundle_digest = bundle_digest
        self.xgb_model = xgb_model
        self.ensemble_model = ensemble_model
        self.scaler = scaler
        self.target_len = target_len
        self.calibrator = calibrator or TemperatureCalibrator(
            {c: 1.0 for c in HYDRAULIC_CLASS_MAP}, version="uncalibrated_identity"
        )
        self.policy = policy or SelectivePolicy(min_confidence=0.45, min_mean_valid_fraction=0.35)
        self.quality_monitor = quality_monitor
        self.acquisition_type = acquisition_type
        self.supported_asset_types = supported_asset_types
        if self.model is not None:
            self.model.eval()

    def metadata(self) -> dict[str, Any]:
        return {
            "model_id": self.model_id,
            "model_kind": self.model_kind,
            "model_hash": self.model_hash,
            "bundle_digest": self.bundle_digest,
            "preprocessing_hash": self.scaler.fit_hash(),
            "calibration_version": self.calibrator.version,
            "policy_version": self.policy.version,
            "acquisition_type": self.acquisition_type,
            "target_len": self.target_len,
            "supported_asset_types": list(self.supported_asset_types),
            "verified": self.model_hash != "untrained_demo_only",
        }


def _load_single_bundle_state(reg: LocalModelRegistry, model_id: str, model_version: str) -> LoadedModelState:
    bundle = reg.verify_bundle(model_id, model_version)
    bdir = reg.bundle_dir(bundle.model_id, bundle.model_version)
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

    arch_low = bundle.architecture.lower()
    if "ensemble" in arch_low or (bdir / "lr_model.json").is_file():
        lr_m = PureJsonLinearModel.from_dict(json.loads((bdir / "lr_model.json").read_text(encoding="utf-8")))
        xgb_m = NativeXGBMultiHead.load_from_dir(bdir)
        cnn_m = CompactCNN1D(len(HYDRAULIC_CHANNEL_ORDER), HYDRAULIC_CLASS_MAP, hidden_dim=48)
        state = torch.load(bdir / "best.pt", map_location="cpu", weights_only=True)
        cnn_m.load_state_dict(state["model_state"])
        mt = cal_d["member_temperatures"]
        ens = CalibratedHybridEnsemble(
            lr_model=lr_m,
            xgb_model=xgb_m,
            cnn_model=cnn_m,
            lr_temps=mt["lr"],
            xgb_temps=mt["xgb"],
            cnn_temps=mt["cnn"],
            weights=cal_d["weights"],
        )
        return LoadedModelState(
            f"{bundle.model_id}@{bundle.model_version}",
            bundle.bundle_digest,
            None,
            scaler,
            target_len=120,
            calibrator=cal,
            policy=pol,
            quality_monitor=qmon,
            acquisition_type=bundle.acquisition_type.value,
            supported_asset_types=("hydraulic_test_rig",),
            model_kind="ensemble_lr_xgb_cnn",
            bundle_digest=bundle.bundle_digest,
            ensemble_model=ens,
        )
    if "xgb" in arch_low or (bdir / "xgb_cooler_condition.json").is_file():
        xgb_m = NativeXGBMultiHead.load_from_dir(bdir)
        return LoadedModelState(
            f"{bundle.model_id}@{bundle.model_version}",
            bundle.bundle_digest,
            None,
            scaler,
            target_len=120,
            calibrator=cal,
            policy=pol,
            quality_monitor=qmon,
            acquisition_type=bundle.acquisition_type.value,
            supported_asset_types=("hydraulic_test_rig",),
            model_kind="xgb_238",
            bundle_digest=bundle.bundle_digest,
            xgb_model=xgb_m,
        )

    mdl = CompactCNN1D(len(HYDRAULIC_CHANNEL_ORDER), HYDRAULIC_CLASS_MAP, hidden_dim=48)
    state = torch.load(bdir / "best.pt", map_location="cpu", weights_only=True)
    mdl.load_state_dict(state["model_state"])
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
        supported_asset_types=("hydraulic_test_rig",),
        model_kind="cnn1d",
        bundle_digest=bundle.bundle_digest,
    )


def load_verified_bundle_from_registry(reg_root: Path = Path("artifacts/registry")) -> LoadedModelState | None:
    """Load active verified immutable bundle from LocalModelRegistry (checks all SHA-256 hashes)."""
    if not (reg_root / "registry_state.json").is_file():
        return None
    reg = LocalModelRegistry(reg_root)
    bundle = reg.active_bundle()
    if bundle is None:
        return None
    return _load_single_bundle_state(reg, bundle.model_id, bundle.model_version)


def load_fallback_checkpoint_state() -> LoadedModelState | None:
    """Load verified stage2 checkpoint if registry_state.json is absent; returns None otherwise."""
    ckpt = Path("artifacts/runs/stage2_uci447_seed42/checkpoints/cnn1d_seed42/best.pt")
    scaler_p = Path("artifacts/runs/stage2_uci447_seed42/checkpoints/cnn1d_seed42/scaler.json")
    if ckpt.is_file() and scaler_p.is_file():
        mdl = CompactCNN1D(len(HYDRAULIC_CHANNEL_ORDER), HYDRAULIC_CLASS_MAP, hidden_dim=48)
        state = torch.load(ckpt, map_location="cpu", weights_only=True)
        mdl.load_state_dict(state["model_state"])
        scaler = ChannelScaler.from_dict(json.loads(scaler_p.read_text(encoding="utf-8")))
        return LoadedModelState(
            "cnn1d_uci447_seed42",
            sha256_file(ckpt),
            mdl,
            scaler,
            target_len=120,
            acquisition_type="real_lab_rig",
            supported_asset_types=("hydraulic_test_rig",),
        )
    return None


def verify_prediction_record_integrity(record_dict: dict[str, Any]) -> tuple[bool, str]:
    """Validate PredictionRecord schema and cryptographic record_digest against tampering."""
    if not record_dict.get("record_digest"):
        return False, "Missing record_digest"
    try:
        PredictionRecord.model_validate(record_dict)
    except Exception as exc:
        return False, f"Integrity check failed: {exc}"
    return True, "ok"


def _compute_input_manifest_hash(
    *,
    sample_id: str,
    dataset_id: str,
    observed_until: float,
    tenant_id: str | None,
    asset_id: str | None,
    channels: dict[str, list[float | None]],
    masks: dict[str, list[bool]] | None,
    x_t: torch.Tensor,
    m_t: torch.Tensor,
) -> str:
    """Content-sensitive SHA-256 over raw channel values/masks, rates, and model-input tensors.

    Prevents hash collisions between distinct waveforms of equal length and valid_fraction.
    """
    raw_channel_digests: dict[str, str] = {}
    for ch in HYDRAULIC_CHANNEL_ORDER:
        vals = channels.get(ch, [])
        req_mask = masks.get(ch) if masks else None
        norm_vals: list[float | None] = []
        norm_mask: list[bool] = []
        for idx, v in enumerate(vals):
            finite = v is not None and math.isfinite(float(v))
            explicit_ok = bool(req_mask[idx]) if req_mask is not None else True
            is_valid = finite and explicit_ok
            norm_vals.append(round(float(v), 6) if (is_valid and v is not None) else None)
            norm_mask.append(is_valid)
        raw_channel_digests[ch] = sha256_canonical({"v": norm_vals, "m": norm_mask})

    x_bytes = np.ascontiguousarray(x_t.detach().cpu().numpy(), dtype="<f4").tobytes()
    m_bytes = np.packbits(np.ascontiguousarray(m_t.detach().cpu().numpy(), dtype=np.uint8)).tobytes()
    return sha256_canonical(
        {
            "sample_id": sample_id,
            "dataset_id": dataset_id,
            "observed_until": round(float(observed_until), 6),
            "tenant_id": tenant_id,
            "asset_id": asset_id,
            "sampling_rates_hz": {ch: float(HYDRAULIC_CHANNELS[ch].sampling_rate_hz) for ch in HYDRAULIC_CHANNEL_ORDER},
            "channel_lengths": {ch: len(channels.get(ch, [])) for ch in HYDRAULIC_CHANNEL_ORDER},
            "raw_channel_sha256": raw_channel_digests,
            "resampled_tensor_sha256": sha256_bytes(x_bytes),
            "resampled_mask_sha256": sha256_bytes(m_bytes),
        }
    )


class DiagnosticService:
    """Unified, stateless, thread-safe CPU diagnostic & occlusion service."""

    def __init__(self, models: dict[str, LoadedModelState] | None = None, *, reg_root: Path | None = None, active_model_id: str | None = None) -> None:
        torch.set_num_threads(1)
        self.registry: dict[str, LoadedModelState] = dict(models or {})
        self.reg_root = reg_root
        self.active_model_id = active_model_id or (next(iter(self.registry.keys())) if self.registry else None)

    @classmethod
    def from_default_registry(cls, reg_root: Path = Path("artifacts/registry"), *, allow_unverified_empty: bool = False) -> DiagnosticService:
        loaded: dict[str, LoadedModelState] = {}
        active_key: str | None = None
        if (reg_root / "registry_state.json").is_file():
            reg = LocalModelRegistry(reg_root)
            try:
                active_b = reg.active_bundle()
            except CorruptBundleError as exc:
                if "Bundle file missing" in str(exc) and allow_unverified_empty:
                    logger.warning("Verified bundle weights absent under '%s' (%s); diagnostic inference will return 503.", reg_root, exc)
                    active_b = None
                else:
                    raise
            if active_b is not None:
                active_key = f"{active_b.model_id}@{active_b.model_version}"
                st_act = _load_single_bundle_state(reg, active_b.model_id, active_b.model_version)
                loaded[active_key] = st_act
            # Load remaining verified immutable bundles for shadow comparison, promotion & rollback (C202/C203)
            for item in reg.list_bundles():
                key = str(item["key"])
                if key in loaded:
                    continue
                try:
                    loaded[key] = _load_single_bundle_state(reg, str(item["model_id"]), str(item["model_version"]))
                except (CorruptBundleError, FileNotFoundError, ImportError) as exc:
                    if allow_unverified_empty or "Missing native XGBoost" in str(exc):
                        logger.warning("Skipping optional bundle '%s': %s", key, exc)
                    else:
                        raise
        if not loaded:
            fb = load_fallback_checkpoint_state()
            if fb is not None:
                loaded[fb.model_id] = fb
                active_key = fb.model_id
        if not loaded:
            if allow_unverified_empty:
                return cls({}, reg_root=reg_root)
            raise ModelUnavailableError(f"No verified diagnostic model bundle found under '{reg_root}'")
        return cls(loaded, reg_root=reg_root, active_model_id=active_key)

    def promote_active_model(self, model_id: str) -> dict[str, Any]:
        """Atomically promote a verified registered model bundle to active (C203)."""
        if model_id not in self.registry:
            raise UnknownModelError(f"Unknown model_id '{model_id}'")
        if self.reg_root is not None and (self.reg_root / "registry_state.json").is_file():
            reg = LocalModelRegistry(self.reg_root)
            mid, mver = model_id.split("@", 1)
            state = reg.promote(mid, mver)
        else:
            state = {"active": model_id, "history": [self.active_model_id] if self.active_model_id and self.active_model_id != model_id else []}
        self.active_model_id = model_id
        return state

    def rollback_active_model(self) -> dict[str, Any]:
        """Roll back atomically to the previously active verified bundle (C203)."""
        if self.reg_root is None or not (self.reg_root / "registry_state.json").is_file():
            raise RuntimeError("No file-backed registry available for rollback")
        reg = LocalModelRegistry(self.reg_root)
        state = reg.rollback()
        prev_key = str(state["active"])
        if prev_key not in self.registry:
            mid, mver = prev_key.split("@", 1)
            self.registry[prev_key] = _load_single_bundle_state(reg, mid, mver)
        self.active_model_id = prev_key
        return state

    def sync_active_from_store(self, repo: Any, *, scope: str = "global") -> tuple[str | None, int | None]:
        """Refresh active_model_id from shared DB registry state (C221).

        Fails closed (raises ModelUnavailableError) if the shared registry points to a model
        that is not loaded/verified locally — never silently falls back to a stale model!
        """
        if not hasattr(repo, "get_registry_state"):
            return self.active_model_id, None
        st = repo.get_registry_state(scope)
        if not st:
            return self.active_model_id, None
        target = str(st.get("active_model_id", "")).strip()
        gen = int(st["generation"]) if st.get("generation") is not None else None
        if target and target not in self.registry:
            raise ModelUnavailableError(
                f"Shared registry active_model_id '{target}' (generation={gen}) is unavailable/unverified on this replica"
            )
        if target and target != self.active_model_id:
            self.active_model_id = target
        return self.active_model_id, gen

    def list_models(self) -> list[dict[str, Any]]:
        return [{**st.metadata(), "active": mid == self.active_model_id} for mid, st in self.registry.items()]

    def select_model(self, model_id: str | None = None) -> LoadedModelState:
        if not self.registry:
            raise ModelUnavailableError("No verified diagnostic model loaded")
        chosen = model_id or self.active_model_id or next(iter(self.registry.keys()))
        if chosen not in self.registry:
            raise UnknownModelError(f"Unknown model_id '{chosen}'")
        return self.registry[chosen]

    def _prepare_tensors(
        self,
        st: LoadedModelState,
        channels: dict[str, list[float | None]],
        masks: dict[str, list[bool]] | None,
    ) -> tuple[torch.Tensor, torch.Tensor, dict[str, Any], dict[str, np.ndarray], dict[str, np.ndarray]]:
        raw_arrays: dict[str, np.ndarray] = {}
        raw_masks: dict[str, np.ndarray] = {}
        sig_res: list[np.ndarray] = []
        msk_res: list[np.ndarray] = []
        n_flagged_fallback = 0

        for ch in HYDRAULIC_CHANNEL_ORDER:
            if ch not in channels or len(channels[ch]) == 0:
                arr = np.zeros(st.target_len, dtype=np.float32)
                msk = np.zeros(st.target_len, dtype=bool)
                raw_arrays[ch] = arr
                raw_masks[ch] = msk
                sig_res.append(arr)
                msk_res.append(msk)
                n_flagged_fallback += 1
                continue
            vals_raw = channels[ch]
            req_mask = masks.get(ch) if masks else None
            if req_mask is not None and len(req_mask) != len(vals_raw):
                raise DiagnosticInputError(f"Mask length mismatch on channel '{ch}'")
            arr_np = np.array([0.0 if v is None else float(v) for v in vals_raw], dtype=np.float32)
            msk_np = np.array([v is not None and math.isfinite(float(v)) for v in vals_raw], dtype=bool)
            if req_mask is not None:
                msk_np &= np.asarray(req_mask, dtype=bool)
            raw_arrays[ch] = arr_np
            raw_masks[ch] = msk_np

            mu = st.scaler.means.get(ch, 0.0)
            sd = st.scaler.stds.get(ch, 1.0)
            scaled = np.where(msk_np, (arr_np - mu) / sd, 0.0).astype(np.float32)
            r_x, r_m = antialias_resample_1d(scaled, msk_np, st.target_len)
            sig_res.append(r_x)
            msk_res.append(r_m)
            if not msk_np.any():
                n_flagged_fallback += 1

        if st.quality_monitor is not None:
            per_ch_q, q_summary = st.quality_monitor.score_cycle(raw_arrays, raw_masks)
            q_summary = dict(q_summary)
            if isinstance(per_ch_q, np.ndarray) and per_ch_q.ndim == 2:
                per_ch_dict = {}
                for ci, ch in enumerate(HYDRAULIC_CHANNEL_ORDER):
                    row = per_ch_q[ci].tolist()
                    per_ch_dict[ch] = {
                        "valid_fraction": round(float(row[0]), 4),
                        "clip_fraction": round(float(row[1]), 4) if len(row) > 1 else 0.0,
                        "flatline": bool(row[2] > 0.5) if len(row) > 2 else False,
                        "vector": [round(float(v), 4) for v in row],
                    }
                q_summary["per_channel"] = per_ch_dict
            else:
                q_summary["per_channel"] = {
                    ch: {"valid_fraction": round(float(raw_masks[ch].mean()) if raw_masks[ch].size else 0.0, 4)}
                    for ch in HYDRAULIC_CHANNEL_ORDER
                }
        else:
            valid_fracs = [float(raw_masks[ch].mean()) if raw_masks[ch].size else 0.0 for ch in HYDRAULIC_CHANNEL_ORDER]
            all_miss = all(vf == 0.0 for vf in valid_fracs)
            q_summary = {
                "all_missing": all_miss,
                "mean_valid_fraction": float(np.mean(valid_fracs)),
                "n_channels_total": len(HYDRAULIC_CHANNEL_ORDER),
                "n_channels_flagged": n_flagged_fallback,
                "flags": ["ALL_MISSING"] if all_miss else [],
                "per_channel": {
                    ch: {"valid_fraction": round(float(raw_masks[ch].mean()) if raw_masks[ch].size else 0.0, 4), "flags": ["MISSING"] if not raw_masks[ch].any() else []}
                    for ch in HYDRAULIC_CHANNEL_ORDER
                },
            }

        x_t = torch.from_numpy(np.stack(sig_res, axis=0)).unsqueeze(0)
        m_t = torch.from_numpy(np.stack(msk_res, axis=0)).unsqueeze(0)
        return x_t, m_t, q_summary, raw_arrays, raw_masks

    def _predict_probs(
        self,
        st: LoadedModelState,
        x_t: torch.Tensor,
        m_t: torch.Tensor,
        raw_arrays: dict[str, np.ndarray],
        raw_masks: dict[str, np.ndarray],
    ) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
        if st.model_kind == "ensemble_lr_xgb_cnn" and st.ensemble_model is not None:
            x_238 = extract_rich_238_features_arrays(raw_arrays, raw_masks)
            cal_probs_np = st.ensemble_model.predict_cal_probs(x_238, x_t, m_t)
            return cal_probs_np, cal_probs_np
        if st.model_kind == "xgb_238" and st.xgb_model is not None:
            x_238 = extract_rich_238_features_arrays(raw_arrays, raw_masks)
            raw_probs_np = st.xgb_model.predict_probs(x_238)
            logits_np = {c: np.log(np.clip(pv, 1e-12, 1.0)) for c, pv in raw_probs_np.items()}
            return st.calibrator.transform_logits(logits_np), raw_probs_np
        assert st.model is not None
        with torch.no_grad():
            logits_t = st.model(x_t, m_t)
        logits_np = {c: t.detach().cpu().numpy() for c, t in logits_t.items()}
        return st.calibrator.transform_logits(logits_np), {c: softmax_np(lg) for c, lg in logits_np.items()}

    def diagnose(
        self,
        *,
        sample_id: str,
        work_unit_id: str,
        dataset_id: str,
        group_id: str,
        observed_until: float,
        channels: dict[str, list[float | None]],
        masks: dict[str, list[bool]] | None = None,
        model_id: str | None = None,
        synthetic_or_demo: bool = False,
        auth_mode: str = "local_only",
        tenant_id: str | None = None,
        asset_id: str | None = None,
        acquisition_type_override: str | None = None,
        compute_attribution: bool = False,
        window_metadata: dict[str, Any] | None = None,
        registry_generation: int | None = None,
    ) -> tuple[PredictionRecord, dict[str, Any]]:
        if dataset_id not in KNOWN_DATASET_IDS:
            raise DiagnosticInputError(f"Unsupported dataset_id '{dataset_id}'; refusing provenance coercion.")
        st = self.select_model(model_id)
        t0 = time.perf_counter()
        x_t, m_t, q_summary, raw_arrays, raw_masks = self._prepare_tensors(st, channels, masks)
        cal_probs_np, raw_probs_np = self._predict_probs(st, x_t, m_t, raw_arrays, raw_masks)

        comp_probs: dict[str, dict[str, float]] = {}
        pred_labels: dict[str, str] = {}
        uncertainty: dict[str, float] = {}
        for comp, classes in HYDRAULIC_CLASS_MAP.items():
            pv = cal_probs_np[comp][0]
            comp_probs[comp] = {cls_name: float(pv[j]) for j, cls_name in enumerate(classes)}
            pred_labels[comp] = classes[int(np.argmax(pv))]
            ent = float(-np.sum(np.clip(pv, 1e-12, 1.0) * np.log(np.clip(pv, 1e-12, 1.0))))
            uncertainty[comp] = ent / max(1e-9, math.log(len(classes)))

        abstain, reasons, joint_conf = st.policy.decide(comp_probs, q_summary)
        if q_summary.get("all_missing", False) or abstain:
            for comp in HYDRAULIC_CLASS_MAP:
                pred_labels[comp] = "UNKNOWN"

        attr_payload: dict[str, Any] | None = None
        if compute_attribution:
            attr_payload = self._occlusion_from_tensors(st, x_t, m_t, comp_probs, raw_arrays, raw_masks)

        input_digest = _compute_input_manifest_hash(
            sample_id=sample_id,
            dataset_id=dataset_id,
            observed_until=observed_until,
            tenant_id=tenant_id,
            asset_id=asset_id,
            channels=channels,
            masks=masks,
            x_t=x_t,
            m_t=m_t,
        )
        lat_ms = (time.perf_counter() - t0) * 1000.0
        acq_type = acquisition_type_override or st.acquisition_type
        prov: dict[str, Any] = {"acquisition_type": acq_type, "auth_mode": auth_mode}
        if tenant_id is not None:
            prov["tenant_id"] = tenant_id
        if asset_id is not None:
            prov["asset_id"] = asset_id

        evidence_dict: dict[str, Any] = {
            "advisory_only": True,
            "not_early_warning": True,
            "synthetic_or_demo": synthetic_or_demo,
            "raw_max_conf": {c: float(np.max(raw_probs_np[c][0])) for c in HYDRAULIC_CLASS_MAP},
            "occlusion_computed": compute_attribution,
        }
        if window_metadata is not None:
            evidence_dict["window_assembly"] = window_metadata
        if registry_generation is not None:
            evidence_dict["registry_generation"] = int(registry_generation)

        rec = PredictionRecord(
            sample_id=sample_id,
            work_unit_id=work_unit_id,
            dataset_id=dataset_id,
            group_id=group_id,
            observed_until=observed_until,
            model_id=st.model_id,
            model_hash=st.model_hash,
            preprocessing_hash=st.scaler.fit_hash(),
            calibration_hash=sha256_canonical(st.calibrator.temperatures),
            policy_version=st.policy.version,
            input_manifest_hash=input_digest,
            prediction_time=_utc_now(),
            component_probabilities=comp_probs,
            predicted_labels=pred_labels,
            uncertainty=uncertainty,
            quality={
                "all_missing": q_summary["all_missing"],
                "mean_valid_fraction": q_summary["mean_valid_fraction"],
                "n_channels_flagged": q_summary["n_channels_flagged"],
                "joint_min_confidence": joint_conf,
                "flags": q_summary.get("flags", []),
                "per_channel": q_summary.get("per_channel", {}),
            },
            abstain=abstain,
            reason_codes=reasons,
            evidence=evidence_dict,
            latency_ms=lat_ms,
            provenance=prov,
        ).sealed()
        return rec, {"quality_summary": q_summary, "attribution": attr_payload}

    def _occlusion_from_tensors(
        self,
        st: LoadedModelState,
        x_t: torch.Tensor,
        m_t: torch.Tensor,
        base_probs: dict[str, dict[str, float]],
        raw_arrays: dict[str, np.ndarray],
        raw_masks: dict[str, np.ndarray],
    ) -> dict[str, Any]:
        """Batched per-sensor occlusion sensitivity (zero + mask=0 per channel, sum |delta P|).

        Executes ONE batched pass over all present channels (C206 optimization) instead of 17
        sequential single-sample passes. Associative sensitivity ONLY — NOT physical causality.
        """
        present_indices = [ci for ci in range(len(HYDRAULIC_CHANNEL_ORDER)) if bool(m_t[0, ci].any().item())]
        delta_by_ci: dict[int, float] = {}
        if present_indices:
            k = len(present_indices)
            x_batch = x_t.repeat(k, 1, 1)
            m_batch = m_t.repeat(k, 1, 1)
            for bi, ci in enumerate(present_indices):
                x_batch[bi, ci] = 0.0
                m_batch[bi, ci] = False
            if st.model_kind in ("ensemble_lr_xgb_cnn", "xgb_238"):
                base_238 = extract_rich_238_features_arrays(raw_arrays, raw_masks)
                x_238_batch = np.repeat(base_238[None, :], k, axis=0)
                for bi, ci in enumerate(present_indices):
                    x_238_batch[bi, ci * 14 : (ci + 1) * 14] = 0.0
                if st.model_kind == "ensemble_lr_xgb_cnn" and st.ensemble_model is not None:
                    occ_probs = st.ensemble_model.predict_cal_probs(x_238_batch, x_batch, m_batch)
                elif st.xgb_model is not None:
                    raw_p = st.xgb_model.predict_probs(x_238_batch)
                    occ_probs = st.calibrator.transform_logits({c: np.log(np.clip(pv, 1e-12, 1.0)) for c, pv in raw_p.items()})
                else:
                    occ_probs = {}
            else:
                assert st.model is not None
                with torch.no_grad():
                    occ_logits = {c: t.detach().cpu().numpy() for c, t in st.model(x_batch, m_batch).items()}
                occ_probs = st.calibrator.transform_logits(occ_logits)
            for bi, ci in enumerate(present_indices):
                delta = 0.0
                for comp, classes in HYDRAULIC_CLASS_MAP.items():
                    base_vec = np.asarray([base_probs[comp][cls_n] for cls_n in classes], dtype=np.float64)
                    delta += float(np.sum(np.abs(base_vec - occ_probs[comp][bi])))
                delta_by_ci[ci] = delta

        scores: list[dict[str, Any]] = []
        tot = sum(delta_by_ci.values())
        for ci, ch in enumerate(HYDRAULIC_CHANNEL_ORDER):
            if ci not in delta_by_ci:
                scores.append({"sensor": ch, "raw_delta_l1": 0.0, "normalized_weight": 0.0, "present": False})
            else:
                dv = delta_by_ci[ci]
                scores.append(
                    {
                        "sensor": ch,
                        "raw_delta_l1": round(dv, 5),
                        "normalized_weight": round(dv / tot, 4) if tot > 1e-12 else 0.0,
                        "present": True,
                    }
                )
        scores.sort(key=lambda d: float(d["raw_delta_l1"]), reverse=True)
        return {
            "method": "per_channel_mask_occlusion_l1_batched",
            "model_id": st.model_id,
            "model_hash": st.model_hash,
            "causal_claim": False,
            "note": "Perturbation sensitivity measuring probability shift when masking each channel; NOT proven physical causality.",
            "sensors": scores,
        }
