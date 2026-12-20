"""Per-sensor occlusion evidence attribution, faithfulness check, and stability test (C29).

Produces non-causal associative evidence records indicating which sensors, when masked out,
most change the predicted probability of the top diagnosed class.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import torch
import torch.nn as nn


@torch.no_grad()
def compute_sensor_occlusion(
    model: nn.Module,
    x: torch.Tensor,
    mask: torch.Tensor,
    channel_names: tuple[str, ...],
    class_map: dict[str, list[str]],
    *,
    quality: torch.Tensor | None = None,
    device: str = "cpu",
    top_k: int = 5,
) -> dict[str, Any]:
    """Compute per-channel probability drop when each channel is occluded for a single cycle (1, C, L)."""
    dev = torch.device(device)
    model.eval()
    model.to(dev)
    x_d = x.to(dev)
    m_d = mask.to(dev).bool()
    q_d = quality.to(dev) if quality is not None else None

    def _run(xx: torch.Tensor, mm: torch.Tensor, qq: torch.Tensor | None) -> dict[str, np.ndarray]:
        lg = model(xx, mm, qq) if qq is not None else model(xx, mm)
        out: dict[str, np.ndarray] = {}
        for comp, t in lg.items():
            z = t[0].detach().cpu().numpy().astype(np.float64)
            z -= np.max(z)
            e = np.exp(z)
            out[comp] = e / np.clip(np.sum(e), 1e-12, None)
        return out

    base_probs = _run(x_d, m_d, q_d)
    target_idx = {c: int(np.argmax(base_probs[c])) for c in class_map}
    base_conf = {c: float(base_probs[c][target_idx[c]]) for c in class_map}

    per_comp_drops: dict[str, dict[str, float]] = {c: {} for c in class_map}
    for ch_i, ch_name in enumerate(channel_names):
        if not bool(m_d[0, ch_i].any()):
            for c in class_map:
                per_comp_drops[c][ch_name] = 0.0
            continue
        x_occ = x_d.clone()
        m_occ = m_d.clone()
        q_occ = q_d.clone() if q_d is not None else None
        x_occ[0, ch_i, :] = 0.0
        m_occ[0, ch_i, :] = False
        if q_occ is not None:
            q_occ[0, ch_i, 0] = 0.0  # valid_frac
            q_occ[0, ch_i, 1] = 1.0  # missing_frac
            q_occ[0, ch_i, 3] = 1.0  # flatline/missing
        occ_probs = _run(x_occ, m_occ, q_occ)
        for c in class_map:
            per_comp_drops[c][ch_name] = float(base_conf[c] - float(occ_probs[c][target_idx[c]]))

    top_sensors: dict[str, list[dict[str, Any]]] = {}
    for c in class_map:
        ranked = sorted(per_comp_drops[c].items(), key=lambda kv: abs(kv[1]), reverse=True)
        top_sensors[c] = [{"channel": ch, "prob_drop": float(val)} for ch, val in ranked[:top_k]]

    # Faithfulness check: remove top-k vs bottom-k sensors and compare confidence drop
    faithfulness: dict[str, dict[str, float]] = {}
    for c in class_map:
        ranked = sorted(per_comp_drops[c].items(), key=lambda kv: kv[1], reverse=True)
        k_use = min(3, len(ranked))
        top_chs = [channel_names.index(ch) for ch, _ in ranked[:k_use]]
        bot_chs = [channel_names.index(ch) for ch, _ in ranked[-k_use:]]

        def _drop_subset(idxs: list[int], _c: str = c) -> float:
            x_s = x_d.clone()
            m_s = m_d.clone()
            q_s = q_d.clone() if q_d is not None else None
            for ci in idxs:
                x_s[0, ci, :] = 0.0
                m_s[0, ci, :] = False
                if q_s is not None:
                    q_s[0, ci, 0] = 0.0
                    q_s[0, ci, 1] = 1.0
                    q_s[0, ci, 3] = 1.0
            p_s = _run(x_s, m_s, q_s)[_c]
            return float(base_conf[_c] - float(p_s[target_idx[_c]]))

        top_drop = _drop_subset(top_chs)
        bot_drop = _drop_subset(bot_chs)
        faithfulness[c] = {
            "top_k_drop": top_drop,
            "bottom_k_drop": bot_drop,
            "faithfulness_gap": float(top_drop - bot_drop),
        }

    return {
        "method": "single_channel_mask_occlusion",
        "causal_claim": False,
        "note": "Associative sensitivity only; NOT causal physical root-cause proof.",
        "top_sensors": top_sensors,
        "all_channel_drops": per_comp_drops,
        "faithfulness": faithfulness,
    }


def perturbation_rank_consistency(
    drops_a: dict[str, float],
    drops_b: dict[str, float],
) -> float:
    """Spearman rank correlation between two attribution maps under minor perturbation."""
    keys = sorted(set(drops_a.keys()) & set(drops_b.keys()))
    if len(keys) < 2:
        return 1.0
    a = np.array([drops_a[k] for k in keys], dtype=np.float64)
    b = np.array([drops_b[k] for k in keys], dtype=np.float64)
    if np.std(a) < 1e-12 or np.std(b) < 1e-12:
        return 0.0
    ra = np.argsort(np.argsort(a))
    rb = np.argsort(np.argsort(b))
    corr = float(np.corrcoef(ra, rb)[0, 1])
    return corr if np.isfinite(corr) else 0.0
