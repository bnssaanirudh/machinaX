"""Compact mask-aware 1D-CNN multi-component baseline (C12)."""

from __future__ import annotations

import torch
import torch.nn as nn


class CompactCNN1D(nn.Module):
    """Lightweight temporal 1D-CNN operating on unified-length stacked channels + masks.

    Expects ``x`` of shape ``(B, C, L)`` and optional boolean ``mask`` of shape ``(B, C, L)``.
    Appends channel validity mask as extra input planes so missing segments are explicit.
    """

    def __init__(
        self,
        in_channels: int,
        class_map: dict[str, list[str]],
        hidden_dim: int = 48,
        dropout: float = 0.15,
    ) -> None:
        super().__init__()
        self.in_channels = in_channels
        self.class_map = {k: list(v) for k, v in class_map.items()}
        self.components = list(class_map.keys())
        self.hidden_dim = hidden_dim

        # Concatenate signal + float validity mask -> 2 * in_channels
        self.backbone = nn.Sequential(
            nn.Conv1d(2 * in_channels, hidden_dim, kernel_size=5, padding=2),
            nn.BatchNorm1d(hidden_dim),
            nn.GELU(),
            nn.Conv1d(hidden_dim, hidden_dim, kernel_size=5, padding=2, groups=1),
            nn.BatchNorm1d(hidden_dim),
            nn.GELU(),
            nn.MaxPool1d(kernel_size=2, stride=2),
            nn.Conv1d(hidden_dim, hidden_dim * 2, kernel_size=3, padding=1),
            nn.BatchNorm1d(hidden_dim * 2),
            nn.GELU(),
            nn.Dropout(dropout),
        )
        feat_dim = hidden_dim * 4  # mean + max pool concat
        self.shared = nn.Sequential(
            nn.Linear(feat_dim, hidden_dim),
            nn.GELU(),
            nn.Dropout(dropout),
        )
        self.heads = nn.ModuleDict(
            {comp: nn.Linear(hidden_dim, len(classes)) for comp, classes in self.class_map.items()}
        )

    def encode(self, x: torch.Tensor, mask: torch.Tensor | None = None) -> torch.Tensor:
        m_float = torch.ones_like(x) if mask is None else mask.to(dtype=x.dtype)
        x_clean = torch.where(m_float > 0.5, x, torch.zeros_like(x))
        inp = torch.cat([x_clean, m_float], dim=1)
        h = self.backbone(inp)
        h_mean = h.mean(dim=-1)
        h_max = h.amax(dim=-1)
        return self.shared(torch.cat([h_mean, h_max], dim=-1))

    def forward(
        self,
        x: torch.Tensor,
        mask: torch.Tensor | None = None,
    ) -> dict[str, torch.Tensor]:
        emb = self.encode(x, mask)
        return {comp: head(emb) for comp, head in self.heads.items()}

    def count_parameters(self) -> int:
        return sum(p.numel() for p in self.parameters() if p.requires_grad)
