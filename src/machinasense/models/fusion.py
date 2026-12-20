"""Quality-conditioned per-sensor fusion and matched comparators (C23, C24)."""

from __future__ import annotations

import torch
import torch.nn as nn


class PerSensorEncoder(nn.Module):
    """Lightweight temporal encoder shared or per-channel producing a fixed embedding."""

    def __init__(self, emb_dim: int = 24) -> None:
        super().__init__()
        self.net = nn.Sequential(
            nn.Conv1d(2, emb_dim, kernel_size=5, padding=2),
            nn.GELU(),
            nn.Conv1d(emb_dim, emb_dim, kernel_size=3, padding=1),
            nn.GELU(),
        )
        self.proj = nn.Linear(emb_dim * 2, emb_dim)

    def forward(self, x_1d: torch.Tensor, m_1d: torch.Tensor) -> torch.Tensor:
        # x_1d, m_1d: (B, L)
        m_f = m_1d.to(dtype=x_1d.dtype)
        x_c = torch.where(m_f > 0.5, x_1d, torch.zeros_like(x_1d))
        inp = torch.stack([x_c, m_f], dim=1)  # (B, 2, L)
        h = self.net(inp)  # (B, D, L)
        h_mean = h.mean(dim=-1)
        h_max = h.amax(dim=-1)
        return self.proj(torch.cat([h_mean, h_max], dim=-1))  # (B, D)


class FusionDiagnosticModel(nn.Module):
    """Component-aware per-sensor encoder + fusion supporting 4 comparator modes (C23, C24).

    Modes:
    - ``concat``: concatenate all channel embeddings (baseline, no gating)
    - ``equal_pool``: uniform mean across channels (ignoring mask weights)
    - ``mask_only``: normalized pooling gated strictly by channel presence mask
    - ``quality_gated``: learned reliability gating conditioned on per-channel embedding + quality vector (C23)
    """

    def __init__(
        self,
        in_channels: int,
        class_map: dict[str, list[str]],
        *,
        mode: str = "quality_gated",
        emb_dim: int = 20,
        quality_dim: int = 6,
        dropout: float = 0.15,
    ) -> None:
        super().__init__()
        if mode not in {"concat", "equal_pool", "mask_only", "quality_gated"}:
            raise ValueError(f"Unsupported fusion mode '{mode}'")
        self.in_channels = in_channels
        self.mode = mode
        self.emb_dim = emb_dim
        self.quality_dim = quality_dim
        self.class_map = {k: list(v) for k, v in class_map.items()}
        self.components = list(class_map.keys())

        self.encoders = nn.ModuleList([PerSensorEncoder(emb_dim) for _ in range(in_channels)])

        self.gate_net: nn.Module | None
        if mode == "quality_gated":
            self.gate_net = nn.Sequential(
                nn.Linear(emb_dim + quality_dim, 16),
                nn.GELU(),
                nn.Linear(16, 1),
            )
        else:
            self.gate_net = None

        fused_dim = in_channels * emb_dim if mode == "concat" else emb_dim
        self.shared = nn.Sequential(
            nn.Linear(fused_dim, 48),
            nn.LayerNorm(48),
            nn.GELU(),
            nn.Dropout(dropout),
        )
        self.heads = nn.ModuleDict(
            {comp: nn.Linear(48, len(classes)) for comp, classes in self.class_map.items()}
        )

    def encode_and_gate(
        self,
        x: torch.Tensor,
        mask: torch.Tensor | None = None,
        quality: torch.Tensor | None = None,
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        """Return ``(fused_embedding[B, D], gate_weights[B, C], all_missing_flag[B])``."""
        if x.ndim != 3 or x.shape[1] != self.in_channels:
            raise ValueError(f"Expected x shape (B, {self.in_channels}, L), got {tuple(x.shape)}")
        bsz = x.shape[0]
        if mask is None:
            m_bool = torch.isfinite(x)
        else:
            if mask.shape != x.shape:
                raise ValueError(f"Mask shape {tuple(mask.shape)} != input shape {tuple(x.shape)}")
            m_bool = mask.bool() & torch.isfinite(x)

        ch_valid = m_bool.any(dim=-1)  # (B, C)
        all_missing = ~ch_valid.any(dim=-1)  # (B,)

        embs = [self.encoders[c](x[:, c, :], m_bool[:, c, :]) for c in range(self.in_channels)]
        E = torch.stack(embs, dim=1)  # (B, C, D)

        if self.mode == "concat":
            E_masked = E * ch_valid.unsqueeze(-1).to(dtype=E.dtype)
            fused = E_masked.reshape(bsz, self.in_channels * self.emb_dim)
            weights = torch.full((bsz, self.in_channels), 1.0 / self.in_channels, device=x.device)
        elif self.mode == "equal_pool":
            weights = torch.full((bsz, self.in_channels), 1.0 / self.in_channels, device=x.device)
            fused = E.mean(dim=1)
        elif self.mode == "mask_only":
            w_raw = ch_valid.to(dtype=E.dtype)
            denom = w_raw.sum(dim=1, keepdim=True).clamp(min=1.0)
            weights = w_raw / denom
            fused = (E * weights.unsqueeze(-1)).sum(dim=1)
        else:
            if quality is None:
                vf = m_bool.to(dtype=E.dtype).mean(dim=-1)
                quality = torch.stack(
                    [
                        vf,
                        1.0 - vf,
                        torch.zeros_like(vf),
                        (~ch_valid).to(dtype=E.dtype),
                        torch.zeros_like(vf),
                        torch.zeros_like(vf),
                    ],
                    dim=-1,
                )
            elif quality.shape != (bsz, self.in_channels, self.quality_dim):
                raise ValueError(
                    f"Quality shape mismatch: got {tuple(quality.shape)}, "
                    f"expected {(bsz, self.in_channels, self.quality_dim)}"
                )
            assert self.gate_net is not None
            gate_in = torch.cat([E, quality.to(dtype=E.dtype)], dim=-1)
            raw_logits = self.gate_net(gate_in).squeeze(-1)  # (B, C)
            # Zero-out completely invalid channels cleanly before softmax
            neg_inf = torch.full_like(raw_logits, -1e9)
            masked_logits = torch.where(ch_valid, raw_logits, neg_inf)
            safe_weights = torch.softmax(masked_logits, dim=-1)
            # Guard all-missing case: weights exactly zero so fused embedding is strictly zero
            weights = torch.where(
                all_missing.unsqueeze(-1),
                torch.zeros_like(safe_weights),
                safe_weights * ch_valid.to(dtype=E.dtype),
            )
            w_sum = weights.sum(dim=-1, keepdim=True)
            weights = torch.where(w_sum > 1e-12, weights / w_sum.clamp(min=1e-12), torch.zeros_like(weights))
            fused = (E * weights.unsqueeze(-1)).sum(dim=1)

        return fused, weights, all_missing

    def forward(
        self,
        x: torch.Tensor,
        mask: torch.Tensor | None = None,
        quality: torch.Tensor | None = None,
    ) -> dict[str, torch.Tensor]:
        fused, _, _ = self.encode_and_gate(x, mask, quality)
        emb = self.shared(fused)
        return {comp: head(emb) for comp, head in self.heads.items()}

    def forward_with_diagnostics(
        self,
        x: torch.Tensor,
        mask: torch.Tensor | None = None,
        quality: torch.Tensor | None = None,
    ) -> dict[str, object]:
        """Return logits, gate weights, and explicit ``must_abstain`` flag on all-missing input."""
        fused, weights, all_missing = self.encode_and_gate(x, mask, quality)
        emb = self.shared(fused)
        logits = {comp: head(emb) for comp, head in self.heads.items()}
        return {
            "logits": logits,
            "gate_weights": weights,
            "must_abstain": all_missing,
        }

    def count_parameters(self) -> int:
        return sum(p.numel() for p in self.parameters() if p.requires_grad)
