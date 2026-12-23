"""Safe zero-pickle tabular (LR + native XGBoost JSON) & hybrid ensemble predictor (C202).

Eliminates pickle/joblib deserialization entirely:
  - LogisticRegression weights/intercepts & StandardScaler params stored as canonical LF JSON.
  - XGBoost boosters stored in native XGBoost JSON format (`save_model`/`load_model`).
  - Optional CompactCNN1D weights loaded strictly via `torch.load(..., weights_only=True)`.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import torch

from machinasense.calibration.temperature import softmax_np
from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_CLASS_MAP

N_RICH_FEATS_PER_CH = 14


def extract_rich_238_features_arrays(
    raw_arrays: dict[str, np.ndarray],
    raw_masks: dict[str, np.ndarray],
) -> np.ndarray:
    """Extract 14 summary features per hydraulic channel (17 * 14 = 238, NaN/Inf-safe)."""
    feats = np.zeros(len(HYDRAULIC_CHANNEL_ORDER) * N_RICH_FEATS_PER_CH, dtype=np.float32)
    for ci, ch in enumerate(HYDRAULIC_CHANNEL_ORDER):
        arr = np.asarray(raw_arrays.get(ch, np.zeros(0, dtype=np.float32)), dtype=np.float32)
        msk = np.asarray(raw_masks.get(ch, np.zeros(0, dtype=bool)), dtype=bool)
        if arr.size == 0 or msk.size != arr.size:
            continue
        msk = msk & np.isfinite(arr)
        base = ci * N_RICH_FEATS_PER_CH
        vf = float(msk.mean()) if msk.size else 0.0
        feats[base + 12] = vf
        if msk.any():
            vv = arr[msk]
            mu = float(vv.mean())
            sd = float(vv.std())
            q10, q25, q50, q75, q90 = np.quantile(vv, [0.1, 0.25, 0.5, 0.75, 0.9])
            vmin = float(vv.min())
            vmax = float(vv.max())
            feats[base : base + 12] = [
                mu,
                sd,
                vmin,
                vmax,
                float(q10),
                float(q25),
                float(q50),
                float(q75),
                float(q90),
                float(np.sqrt(np.mean(vv * vv))),
                float((mu - q50) / max(1e-6, sd)),
                float(vv[-1] - vv[0]),
            ]
            feats[base + 13] = vmax - vmin
    return np.nan_to_num(feats, nan=0.0, posinf=0.0, neginf=0.0)


def extract_rich_238_batch(
    pre: dict[str, tuple[np.ndarray, np.ndarray]],
    indices: list[int],
) -> np.ndarray:
    """Vectorized extraction matching runtime feature layout for training/CV scripts."""
    n = len(indices)
    out = np.zeros((n, len(HYDRAULIC_CHANNEL_ORDER) * N_RICH_FEATS_PER_CH), dtype=np.float32)
    for ri, raw_idx in enumerate(indices):
        raw_a = {ch: pre[ch][0][raw_idx] for ch in HYDRAULIC_CHANNEL_ORDER}
        raw_m = {ch: pre[ch][1][raw_idx] for ch in HYDRAULIC_CHANNEL_ORDER}
        out[ri] = extract_rich_238_features_arrays(raw_a, raw_m)
    return out


class PureJsonLinearModel:
    """Zero-pickle standardized multiclass linear model (exported from sklearn LogisticRegression)."""

    def __init__(
        self,
        *,
        scaler_mean: np.ndarray,
        scaler_scale: np.ndarray,
        heads: dict[str, dict[str, np.ndarray]],
    ) -> None:
        self.scaler_mean = np.asarray(scaler_mean, dtype=np.float64)
        self.scaler_scale = np.where(np.asarray(scaler_scale, dtype=np.float64) == 0.0, 1.0, np.asarray(scaler_scale, dtype=np.float64))
        self.heads = heads

    def predict_logits(self, x_238: np.ndarray) -> dict[str, np.ndarray]:
        x = np.atleast_2d(np.asarray(x_238, dtype=np.float64))
        xs = np.nan_to_num((x - self.scaler_mean) / self.scaler_scale, nan=0.0, posinf=0.0, neginf=0.0)
        return {
            comp: xs @ h["coef"].T + h["intercept"]
            for comp, h in self.heads.items()
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": "pure_json_multiclass_lr_v1",
            "scaler_mean": [round(float(v), 8) for v in self.scaler_mean],
            "scaler_scale": [round(float(v), 8) for v in self.scaler_scale],
            "heads": {
                comp: {
                    "coef": [[round(float(w), 8) for w in row] for row in h["coef"]],
                    "intercept": [round(float(b), 8) for b in h["intercept"]],
                }
                for comp, h in self.heads.items()
            },
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PureJsonLinearModel:
        if data.get("format") != "pure_json_multiclass_lr_v1":
            raise ValueError(f"Unsupported linear model format: {data.get('format')}")
        return cls(
            scaler_mean=np.asarray(data["scaler_mean"], dtype=np.float64),
            scaler_scale=np.asarray(data["scaler_scale"], dtype=np.float64),
            heads={
                comp: {
                    "coef": np.asarray(h["coef"], dtype=np.float64),
                    "intercept": np.asarray(h["intercept"], dtype=np.float64),
                }
                for comp, h in data["heads"].items()
            },
        )


def _probs_to_log_logits(probs: np.ndarray) -> np.ndarray:
    return np.log(np.clip(probs.astype(np.float64), 1e-12, 1.0))


class NativeXGBMultiHead:
    """Zero-pickle XGBoost multi-head wrapper using native XGBoost JSON booster files."""

    def __init__(self, boosters: dict[str, Any]) -> None:
        self.boosters = boosters

    @classmethod
    def load_from_dir(cls, bdir: Path) -> NativeXGBMultiHead:
        import xgboost as xgb

        boosters: dict[str, Any] = {}
        for comp in HYDRAULIC_CLASS_MAP:
            path = bdir / f"xgb_{comp}.json"
            if not path.is_file():
                raise FileNotFoundError(f"Missing native XGBoost JSON booster: {path}")
            b = xgb.Booster()
            b.load_model(str(path))
            boosters[comp] = b
        return cls(boosters)

    def predict_probs(self, x_238: np.ndarray) -> dict[str, np.ndarray]:
        x = np.ascontiguousarray(np.atleast_2d(np.asarray(x_238, dtype=np.float32)))
        out: dict[str, np.ndarray] = {}
        for comp, classes in HYDRAULIC_CLASS_MAP.items():
            # inplace_predict avoids DMatrix allocation overhead per call (C214)
            raw = np.asarray(self.boosters[comp].inplace_predict(x), dtype=np.float64)
            if raw.ndim == 1:
                raw = raw.reshape(x.shape[0], len(classes))
            row_sum = np.clip(raw.sum(axis=1, keepdims=True), 1e-12, None)
            out[comp] = raw / row_sum
        return out

    def predict_logits(self, x_238: np.ndarray) -> dict[str, np.ndarray]:
        probs = self.predict_probs(x_238)
        return {comp: _probs_to_log_logits(pv) for comp, pv in probs.items()}


class CalibratedHybridEnsemble:
    """Calibrated soft-voting ensemble fusing pure-JSON LR + native XGB JSON + CompactCNN1D."""

    def __init__(
        self,
        *,
        lr_model: PureJsonLinearModel,
        xgb_model: NativeXGBMultiHead,
        cnn_model: torch.nn.Module,
        lr_temps: dict[str, float],
        xgb_temps: dict[str, float],
        cnn_temps: dict[str, float],
        weights: dict[str, float],
    ) -> None:
        self.lr_model = lr_model
        self.xgb_model = xgb_model
        self.cnn_model = cnn_model
        self.cnn_model.eval()
        self.lr_temps = lr_temps
        self.xgb_temps = xgb_temps
        self.cnn_temps = cnn_temps
        w_sum = sum(float(weights[k]) for k in ("lr", "xgb", "cnn"))
        if not math.isfinite(w_sum) or w_sum <= 0.0:
            raise ValueError("Ensemble weights must sum to a positive finite number")
        self.weights = {k: float(weights[k]) / w_sum for k in ("lr", "xgb", "cnn")}

    def predict_cal_probs(
        self,
        x_238: np.ndarray,
        x_t: torch.Tensor,
        m_t: torch.Tensor,
    ) -> dict[str, np.ndarray]:
        lr_lg = self.lr_model.predict_logits(x_238)
        xgb_lg = self.xgb_model.predict_logits(x_238)
        with torch.no_grad():
            cnn_lg = {c: t.detach().cpu().numpy() for c, t in self.cnn_model(x_t, m_t).items()}
        out: dict[str, np.ndarray] = {}
        for comp in HYDRAULIC_CLASS_MAP:
            p_lr = softmax_np(lr_lg[comp] / max(0.05, float(self.lr_temps.get(comp, 1.0))))
            p_xgb = softmax_np(xgb_lg[comp] / max(0.05, float(self.xgb_temps.get(comp, 1.0))))
            p_cnn = softmax_np(cnn_lg[comp] / max(0.05, float(self.cnn_temps.get(comp, 1.0))))
            p_mix = self.weights["lr"] * p_lr + self.weights["xgb"] * p_xgb + self.weights["cnn"] * p_cnn
            out[comp] = p_mix / np.clip(p_mix.sum(axis=1, keepdims=True), 1e-12, None)
        return out


def load_json_lf(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))
