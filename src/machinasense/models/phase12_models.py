"""Phase XII neural architectures: InceptionTime1D, CompactTransformer1D, PatchMAE1D (C115, C116)."""

from __future__ import annotations

import torch
import torch.nn as nn
import torch.nn.functional as F


class _InceptionBlock1D(nn.Module):
    def __init__(self, in_ch: int, bottleneck: int = 16, branch_ch: int = 12) -> None:
        super().__init__()
        self.bottleneck = nn.Conv1d(in_ch, bottleneck, kernel_size=1, bias=False)
        self.c3 = nn.Conv1d(bottleneck, branch_ch, kernel_size=3, padding=1, bias=False)
        self.c7 = nn.Conv1d(bottleneck, branch_ch, kernel_size=7, padding=3, bias=False)
        self.c15 = nn.Conv1d(bottleneck, branch_ch, kernel_size=15, padding=7, bias=False)
        self.pool = nn.Sequential(nn.MaxPool1d(kernel_size=3, stride=1, padding=1), nn.Conv1d(in_ch, branch_ch, 1, bias=False))
        self.bn = nn.BatchNorm1d(branch_ch * 4)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        z = self.bottleneck(x)
        out = torch.cat([self.c3(z), self.c7(z), self.c15(z), self.pool(x)], dim=1)
        return F.relu(self.bn(out))


class InceptionTime1D(nn.Module):
    """Compact multi-scale InceptionTime classifier with mask-aware channels & independent heads (C115)."""

    def __init__(self, n_channels: int, class_map: dict[str, list[str]], branch_ch: int = 12, dropout: float = 0.15) -> None:
        super().__init__()
        self.class_map = class_map
        self.b1 = _InceptionBlock1D(n_channels * 2, bottleneck=16, branch_ch=branch_ch)
        d = branch_ch * 4
        self.b2 = _InceptionBlock1D(d, bottleneck=16, branch_ch=branch_ch)
        self.drop = nn.Dropout(dropout)
        self.heads = nn.ModuleDict({k: nn.Linear(d, len(v)) for k, v in class_map.items()})

    def forward(self, x: torch.Tensor, mask: torch.Tensor) -> dict[str, torch.Tensor]:
        m = mask.float()
        h = torch.cat([torch.where(mask, x, torch.zeros_like(x)), m], dim=1)
        h = self.b2(self.b1(h))
        pooled = self.drop(h.mean(dim=-1))
        return {k: head(pooled) for k, head in self.heads.items()}


class CompactTransformer1D(nn.Module):
    """Lightweight Patch-Transformer temporal encoder with independent component heads (C115)."""

    def __init__(
        self,
        n_channels: int,
        class_map: dict[str, list[str]],
        patch_size: int = 10,
        d_model: int = 48,
        n_heads: int = 4,
        n_layers: int = 2,
        dropout: float = 0.15,
    ) -> None:
        super().__init__()
        self.class_map = class_map
        self.patch_size = patch_size
        self.proj = nn.Linear(n_channels * 2 * patch_size, d_model)
        self.pos = nn.Parameter(torch.zeros(1, 32, d_model))
        enc_layer = nn.TransformerEncoderLayer(
            d_model=d_model, nhead=n_heads, dim_feedforward=d_model * 2, dropout=dropout, batch_first=True
        )
        self.encoder = nn.TransformerEncoder(enc_layer, num_layers=n_layers)
        self.norm = nn.LayerNorm(d_model)
        self.drop = nn.Dropout(dropout)
        self.heads = nn.ModuleDict({k: nn.Linear(d_model, len(v)) for k, v in class_map.items()})

    def encode(self, x: torch.Tensor, mask: torch.Tensor) -> torch.Tensor:
        b, c, t_len = x.shape
        p = self.patch_size
        n_p = t_len // p
        xt = torch.where(mask, x, torch.zeros_like(x))[:, :, : n_p * p]
        mt = mask.float()[:, :, : n_p * p]
        xp = torch.cat([xt, mt], dim=1).view(b, c * 2, n_p, p).permute(0, 2, 1, 3).reshape(b, n_p, c * 2 * p)
        h = self.proj(xp) + self.pos[:, :n_p, :]
        h = self.norm(self.encoder(h))
        return h.mean(dim=1)

    def forward(self, x: torch.Tensor, mask: torch.Tensor) -> dict[str, torch.Tensor]:
        z = self.drop(self.encode(x, mask))
        return {k: head(z) for k, head in self.heads.items()}


class PatchMAE1D(nn.Module):
    """Train-only masked-patch self-supervised representation encoder (C116 foundation-style baseline)."""

    def __init__(self, n_channels: int, patch_size: int = 10, d_model: int = 48, n_heads: int = 4) -> None:
        super().__init__()
        self.n_channels = n_channels
        self.patch_size = patch_size
        self.d_model = d_model
        in_dim = n_channels * patch_size
        self.proj = nn.Linear(in_dim, d_model)
        self.mask_tok = nn.Parameter(torch.zeros(1, 1, d_model))
        self.pos = nn.Parameter(torch.zeros(1, 32, d_model))
        enc_layer = nn.TransformerEncoderLayer(
            d_model=d_model, nhead=n_heads, dim_feedforward=d_model * 2, dropout=0.1, batch_first=True
        )
        self.encoder = nn.TransformerEncoder(enc_layer, num_layers=2)
        self.decoder = nn.Linear(d_model, in_dim)

    def _patchify(self, x: torch.Tensor) -> torch.Tensor:
        b, c, t_len = x.shape
        n_p = t_len // self.patch_size
        return x[:, :, : n_p * self.patch_size].view(b, c, n_p, self.patch_size).permute(0, 2, 1, 3).reshape(b, n_p, c * self.patch_size)

    def pretrain_loss(self, x: torch.Tensor, *, mask_ratio: float = 0.4) -> torch.Tensor:
        patches = self._patchify(x)
        b, n_p, _ = patches.shape
        pmask = torch.rand(b, n_p, device=x.device) < mask_ratio
        tok = self.proj(patches)
        tok = torch.where(pmask.unsqueeze(-1), self.mask_tok.expand(b, n_p, -1), tok) + self.pos[:, :n_p, :]
        pred = self.decoder(self.encoder(tok))
        if not pmask.any():
            return F.mse_loss(pred, patches)
        return F.mse_loss(pred[pmask], patches[pmask])

    def encode(self, x: torch.Tensor) -> torch.Tensor:
        patches = self._patchify(x)
        tok = self.proj(patches) + self.pos[:, : patches.shape[1], :]
        return self.encoder(tok).mean(dim=1)
