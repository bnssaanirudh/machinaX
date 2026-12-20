"""Compact GRU and causal dilated TCN comparators for Stage II (C13)."""

from __future__ import annotations

import torch
import torch.nn as nn


class CompactGRU(nn.Module):
    """Lightweight unidirectional GRU (causal temporal sweep) with independent component heads."""

    def __init__(
        self,
        in_channels: int,
        class_map: dict[str, list[str]],
        hidden_dim: int = 48,
        num_layers: int = 1,
        dropout: float = 0.15,
    ) -> None:
        super().__init__()
        self.in_channels = in_channels
        self.class_map = {k: list(v) for k, v in class_map.items()}
        self.components = list(class_map.keys())
        self.hidden_dim = hidden_dim

        self.in_proj = nn.Linear(2 * in_channels, hidden_dim)
        self.gru = nn.GRU(
            input_size=hidden_dim,
            hidden_size=hidden_dim,
            num_layers=num_layers,
            batch_first=True,
            dropout=dropout if num_layers > 1 else 0.0,
        )
        self.norm = nn.LayerNorm(hidden_dim)
        self.drop = nn.Dropout(dropout)
        self.heads = nn.ModuleDict(
            {comp: nn.Linear(hidden_dim, len(classes)) for comp, classes in self.class_map.items()}
        )

    def encode(self, x: torch.Tensor, mask: torch.Tensor | None = None) -> torch.Tensor:
        # x: (B, C, L) -> (B, L, 2C)
        m_float = torch.ones_like(x) if mask is None else mask.to(dtype=x.dtype)
        x_clean = torch.where(m_float > 0.5, x, torch.zeros_like(x))
        seq = torch.cat([x_clean, m_float], dim=1).transpose(1, 2)
        h = self.in_proj(seq)
        out, _ = self.gru(h)
        # Pool last state + mean state for stability across missing tails
        pooled = 0.5 * out[:, -1, :] + 0.5 * out.mean(dim=1)
        return self.drop(self.norm(pooled))

    def forward(self, x: torch.Tensor, mask: torch.Tensor | None = None) -> dict[str, torch.Tensor]:
        emb = self.encode(x, mask)
        return {comp: head(emb) for comp, head in self.heads.items()}

    def count_parameters(self) -> int:
        return sum(p.numel() for p in self.parameters() if p.requires_grad)


class _CausalTCNBlock(nn.Module):
    def __init__(self, channels: int, kernel_size: int, dilation: int, dropout: float) -> None:
        super().__init__()
        self.pad = (kernel_size - 1) * dilation
        self.conv1 = nn.Conv1d(channels, channels, kernel_size, dilation=dilation, padding=0)
        self.norm1 = nn.BatchNorm1d(channels)
        self.conv2 = nn.Conv1d(channels, channels, kernel_size, dilation=dilation, padding=0)
        self.norm2 = nn.BatchNorm1d(channels)
        self.act = nn.GELU()
        self.drop = nn.Dropout(dropout)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h = nn.functional.pad(x, (self.pad, 0))
        h = self.drop(self.act(self.norm1(self.conv1(h))))
        h = nn.functional.pad(h, (self.pad, 0))
        h = self.drop(self.act(self.norm2(self.conv2(h))))
        return self.act(x + h)


class CompactTCN(nn.Module):
    """Lightweight causal dilated TCN comparator (strictly no future leakage)."""

    def __init__(
        self,
        in_channels: int,
        class_map: dict[str, list[str]],
        hidden_dim: int = 40,
        kernel_size: int = 3,
        dilations: tuple[int, ...] = (1, 2, 4),
        dropout: float = 0.15,
    ) -> None:
        super().__init__()
        self.in_channels = in_channels
        self.class_map = {k: list(v) for k, v in class_map.items()}
        self.components = list(class_map.keys())
        self.hidden_dim = hidden_dim

        self.stem = nn.Sequential(
            nn.Conv1d(2 * in_channels, hidden_dim, kernel_size=1),
            nn.BatchNorm1d(hidden_dim),
            nn.GELU(),
        )
        self.blocks = nn.Sequential(
            *[_CausalTCNBlock(hidden_dim, kernel_size, d, dropout) for d in dilations]
        )
        self.shared = nn.Sequential(
            nn.Linear(hidden_dim * 2, hidden_dim),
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
        h = self.blocks(self.stem(inp))
        pooled = torch.cat([h.mean(dim=-1), h[:, :, -1]], dim=-1)
        return self.shared(pooled)

    def forward(self, x: torch.Tensor, mask: torch.Tensor | None = None) -> dict[str, torch.Tensor]:
        emb = self.encode(x, mask)
        return {comp: head(emb) for comp, head in self.heads.items()}

    def count_parameters(self) -> int:
        return sum(p.numel() for p in self.parameters() if p.requires_grad)
