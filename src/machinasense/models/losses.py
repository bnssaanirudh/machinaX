"""Multi-task component loss with legal class maps and masked unavailable labels (C14)."""

from __future__ import annotations

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

IGNORE_LABEL_INDEX = -100


def encode_targets(
    raw_targets: dict[str, list[str | None]],
    class_map: dict[str, list[str]],
) -> dict[str, np.ndarray]:
    """Encode string severity labels to integer indices using legal class maps.

    Unavailable labels (``None`` or ``""``) map to ``IGNORE_LABEL_INDEX = -100``.
    Unknown non-empty labels raise ``ValueError`` (strict legal-severity guard).
    Never accepts ``stable_flag`` as a task target.
    """
    if "stable_flag" in raw_targets or "stable_flag" in class_map:
        raise ValueError("stable_flag is target-side metadata and MUST NOT be encoded as a model head")
    encoded: dict[str, np.ndarray] = {}
    for comp, legal in class_map.items():
        lookup = {cls_name: i for i, cls_name in enumerate(legal)}
        vals = raw_targets[comp]
        out = np.full(len(vals), IGNORE_LABEL_INDEX, dtype=np.int64)
        for i, v in enumerate(vals):
            if v is None or str(v).strip() == "":
                continue
            sv = str(v)
            if sv not in lookup:
                raise ValueError(f"Illegal severity label '{sv}' for '{comp}'; legal={legal}")
            out[i] = lookup[sv]
        encoded[comp] = out
    return encoded


def compute_train_class_weights(
    y_train_encoded: dict[str, np.ndarray],
    class_map: dict[str, list[str]],
) -> dict[str, torch.Tensor]:
    """Compute balanced inverse-frequency class weights strictly from training labels."""
    weights: dict[str, torch.Tensor] = {}
    for comp, legal in class_map.items():
        arr = y_train_encoded[comp]
        valid = arr[arr != IGNORE_LABEL_INDEX]
        n_cls = len(legal)
        counts = np.bincount(valid, minlength=n_cls).astype(np.float64)
        total = float(valid.size)
        n_present = float(np.sum(counts > 0))
        w = np.ones(n_cls, dtype=np.float32)
        if total > 0 and n_present > 0:
            for c_i in range(n_cls):
                if counts[c_i] > 0:
                    w[c_i] = float(total / (n_present * counts[c_i]))
                else:
                    w[c_i] = 1.0
        weights[comp] = torch.from_numpy(w)
    return weights


class MaskedMultiTaskLoss(nn.Module):
    """Per-component cross-entropy supporting masked unavailable labels and head logging."""

    def __init__(
        self,
        components: list[str],
        class_weights: dict[str, torch.Tensor] | None = None,
        head_weights: dict[str, float] | None = None,
    ) -> None:
        super().__init__()
        self.components = list(components)
        self.head_weights = {c: float((head_weights or {}).get(c, 1.0)) for c in self.components}
        self._class_weights = class_weights or {}
        for comp, w in self._class_weights.items():
            self.register_buffer(f"cw_{comp}", w.float())

    def forward(
        self,
        logits: dict[str, torch.Tensor],
        targets: dict[str, torch.Tensor],
    ) -> tuple[torch.Tensor, dict[str, float]]:
        per_head: dict[str, float] = {}
        total_loss: torch.Tensor | None = None
        device = next(iter(logits.values())).device
        for comp in self.components:
            lg = logits[comp]
            tg = targets[comp]
            valid_mask = tg != IGNORE_LABEL_INDEX
            if not valid_mask.any():
                per_head[comp] = 0.0
                continue
            weight_buf = getattr(self, f"cw_{comp}", None)
            loss_c = F.cross_entropy(
                lg[valid_mask],
                tg[valid_mask],
                weight=weight_buf,
            )
            hw = self.head_weights[comp]
            weighted = loss_c * hw
            total_loss = weighted if total_loss is None else total_loss + weighted
            per_head[comp] = float(loss_c.detach().cpu().item())

        if total_loss is None:
            total_loss = torch.zeros((), device=device, requires_grad=True)
        return total_loss, per_head
