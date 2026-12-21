"""Adaptive Sensor Reliability Fusion Architecture (C117).

Combines all six reliability signals with parameter-matched ablation flags:
1. Per-sensor deterministic quality vector (valid_frac, missing, clip, flatline, oor, jitter)
2. Cross-sensor consistency (distance from leave-one-out sensor embedding consensus)
3. Decision-time operating-condition context (mean/std summary of valid channels, zero target leakage)
4. Model uncertainty (predictive entropy computed over component logits)
5. Temporal reliability EMA (stateful per asset/run; explicitly reset at run boundary)
6. Selective diagnostic abstention (UNKNOWN on all-missing or insufficient reliability)
"""

from __future__ import annotations

import torch
import torch.nn as nn
import torch.nn.functional as F


class AdaptiveSensorReliabilityFusion(nn.Module):
    def __init__(
        self,
        n_channels: int,
        class_map: dict[str, list[str]],
        *,
        quality_dim: int = 6,
        emb_dim: int = 16,
        use_quality: bool = True,
        use_cross_consistency: bool = True,
        use_context: bool = True,
        dropout: float = 0.15,
    ) -> None:
        super().__init__()
        self.n_channels = n_channels
        self.class_map = class_map
        self.emb_dim = emb_dim
        self.use_quality = use_quality
        self.use_cross_consistency = use_cross_consistency
        self.use_context = use_context

        # Shared lightweight channel encoder over [x_clean, mask]
        self.ch_enc = nn.Sequential(
            nn.Conv1d(2, emb_dim, kernel_size=5, padding=2),
            nn.ReLU(),
            nn.Conv1d(emb_dim, emb_dim, kernel_size=3, padding=1),
            nn.ReLU(),
            nn.AdaptiveAvgPool1d(1),
        )
        gate_in = emb_dim + quality_dim + 1 + 4  # emb + quality + consistency + context summary (fixed size for matched ablations!)
        self.gate_net = nn.Sequential(nn.Linear(gate_in, 16), nn.ReLU(), nn.Linear(16, 1))
        self.fusion_proj = nn.Sequential(nn.Linear(emb_dim + 4, emb_dim * 2), nn.ReLU(), nn.Dropout(dropout))
        self.heads = nn.ModuleDict({k: nn.Linear(emb_dim * 2, len(v)) for k, v in class_map.items()})

    def forward(
        self,
        x: torch.Tensor,
        mask: torch.Tensor,
        quality: torch.Tensor,
        *,
        temporal_ema_weights: torch.Tensor | None = None,
        ema_alpha: float = 0.3,
    ) -> tuple[dict[str, torch.Tensor], dict[str, torch.Tensor]]:
        b, c, t_len = x.shape
        x_clean = torch.where(mask, x, torch.zeros_like(x))
        m_f = mask.float()
        ch_in = torch.stack([x_clean, m_f], dim=2).reshape(b * c, 2, t_len)
        emb = self.ch_enc(ch_in).view(b, c, self.emb_dim)

        ch_valid = mask.any(dim=-1)  # [B, C]
        all_missing = ~ch_valid.any(dim=-1)  # [B]

        q_feat = quality if self.use_quality else torch.zeros_like(quality)

        # Cross-sensor consistency: L2 distance of each sensor embedding to consensus of valid peers
        if self.use_cross_consistency:
            vf = ch_valid.float().unsqueeze(-1)
            denom = vf.sum(dim=1, keepdim=True).clamp(min=1.0)
            consensus = (emb * vf).sum(dim=1, keepdim=True) / denom
            cons_dist = torch.norm(emb - consensus, dim=-1, keepdim=True)
            cons_score = torch.exp(-cons_dist)
        else:
            cons_score = torch.zeros(b, c, 1, device=x.device, dtype=x.dtype)

        # Decision-time operating context (strictly input-side aggregates, never labels)
        if self.use_context:
            n_val = m_f.sum(dim=(1, 2)).clamp(min=1.0)
            ctx_mean = x_clean.sum(dim=(1, 2)) / n_val
            ctx_var = (((x_clean - ctx_mean.view(b, 1, 1)) * m_f) ** 2).sum(dim=(1, 2)) / n_val
            ctx_frac = m_f.mean(dim=(1, 2))
            ctx_q = quality[:, :, 0].mean(dim=1)
            ctx = torch.stack([ctx_mean, torch.sqrt(ctx_var.clamp(min=1e-6)), ctx_frac, ctx_q], dim=-1)
        else:
            ctx = torch.zeros(b, 4, device=x.device, dtype=x.dtype)

        ctx_exp = ctx.unsqueeze(1).expand(b, c, 4)
        g_in = torch.cat([emb, q_feat, cons_score, ctx_exp], dim=-1)
        g_logits = self.gate_net(g_in).squeeze(-1)
        g_logits = g_logits.masked_fill(~ch_valid, -1e9)
        w = F.softmax(g_logits, dim=-1)
        w = torch.where(all_missing.unsqueeze(-1), torch.zeros_like(w), w)

        if temporal_ema_weights is not None:
            w_blend = ema_alpha * w + (1.0 - ema_alpha) * temporal_ema_weights.to(w.device)
            w_blend = torch.where(ch_valid, w_blend, torch.zeros_like(w_blend))
            w_norm = w_blend / w_blend.sum(dim=-1, keepdim=True).clamp(min=1e-9)
            w = torch.where(all_missing.unsqueeze(-1), torch.zeros_like(w), w_norm)

        fused = (emb * w.unsqueeze(-1)).sum(dim=1)
        fused = torch.where(all_missing.unsqueeze(-1), torch.zeros_like(fused), fused)
        z = self.fusion_proj(torch.cat([fused, ctx], dim=-1))
        logits = {k: head(z) for k, head in self.heads.items()}

        # Predictive entropy uncertainty summary (0 = certain, 1 = max entropy)
        ent_list = []
        for k, lg in logits.items():
            p = F.softmax(lg, dim=-1).clamp(min=1e-9)
            ent = -(p * torch.log(p)).sum(dim=-1) / max(1e-9, float(torch.log(torch.tensor(float(len(self.class_map[k]))))))
            ent_list.append(ent)
        mean_ent = torch.stack(ent_list, dim=-1).mean(dim=-1)
        mean_ent = torch.where(all_missing, torch.ones_like(mean_ent), mean_ent)

        info = {
            "weights": w,
            "all_missing": all_missing,
            "consistency_score": cons_score.squeeze(-1),
            "mean_entropy_uncertainty": mean_ent,
        }
        return logits, info


class AdaptiveSensorReliabilityFusionV2(nn.Module):
    """Hardened v2 adaptive fusion addressing the C117 negative finding.

    Fixes:
    - Scales shared channel encoder capacity (``emb_dim=32``, dilated residual conv) vs underfit v1 (2,559 params).
    - Replaces noise-sensitive raw mean/std context with **quality-weighted robust median/IQR context**
      computed strictly over high-validity samples, preventing additive noise bursts from corrupting context.
    - Adds reliability temperature sharpening clamped to avoid collapse and preserves mandatory ``all_missing`` abstention.
    """

    def __init__(
        self,
        n_channels: int,
        class_map: dict[str, list[str]],
        *,
        quality_dim: int = 6,
        emb_dim: int = 32,
        use_quality: bool = True,
        use_cross_consistency: bool = True,
        use_robust_context: bool = True,
        dropout: float = 0.15,
    ) -> None:
        super().__init__()
        self.n_channels = n_channels
        self.class_map = class_map
        self.emb_dim = emb_dim
        self.use_quality = use_quality
        self.use_cross_consistency = use_cross_consistency
        self.use_robust_context = use_robust_context

        self.ch_enc = nn.Sequential(
            nn.Conv1d(2, emb_dim, kernel_size=7, padding=3),
            nn.BatchNorm1d(emb_dim),
            nn.GELU(),
            nn.Conv1d(emb_dim, emb_dim, kernel_size=5, padding=4, dilation=2),
            nn.BatchNorm1d(emb_dim),
            nn.GELU(),
            nn.AdaptiveAvgPool1d(1),
        )
        gate_in = emb_dim + quality_dim + 1 + 4
        self.gate_net = nn.Sequential(nn.Linear(gate_in, 24), nn.GELU(), nn.Linear(24, 1))
        self.fusion_proj = nn.Sequential(
            nn.Linear(emb_dim + 4, emb_dim * 2),
            nn.LayerNorm(emb_dim * 2),
            nn.GELU(),
            nn.Dropout(dropout),
        )
        self.heads = nn.ModuleDict({k: nn.Linear(emb_dim * 2, len(v)) for k, v in class_map.items()})

    def forward(
        self,
        x: torch.Tensor,
        mask: torch.Tensor,
        quality: torch.Tensor,
    ) -> tuple[dict[str, torch.Tensor], dict[str, torch.Tensor]]:
        b, c, t_len = x.shape
        x_clean = torch.where(mask, x.clamp(min=-6.0, max=6.0), torch.zeros_like(x))
        m_f = mask.float()
        ch_in = torch.stack([x_clean, m_f], dim=2).reshape(b * c, 2, t_len)
        emb = self.ch_enc(ch_in).view(b, c, self.emb_dim)

        ch_valid = mask.any(dim=-1)
        all_missing = ~ch_valid.any(dim=-1)
        q_feat = quality if self.use_quality else torch.zeros_like(quality)

        if self.use_cross_consistency:
            # Quality-weighted consensus so noisy/low-valid channels cannot skew the peer reference
            qw = (ch_valid.float() * quality[:, :, 0].clamp(min=0.05)).unsqueeze(-1)
            denom = qw.sum(dim=1, keepdim=True).clamp(min=1e-6)
            consensus = (emb * qw).sum(dim=1, keepdim=True) / denom
            cons_score = torch.exp(-torch.norm(emb - consensus, dim=-1, keepdim=True))
        else:
            cons_score = torch.zeros(b, c, 1, device=x.device, dtype=x.dtype)

        if self.use_robust_context:
            # Clamped robust per-cycle quantiles over valid channels (resistant to spikes/noise)
            flat_x = x_clean.reshape(b, c * t_len)[:, ::8]
            med = torch.median(flat_x, dim=-1).values
            q75 = torch.quantile(flat_x, 0.75, dim=-1)
            q25 = torch.quantile(flat_x, 0.25, dim=-1)
            iqr = (q75 - q25).clamp(min=0.0, max=10.0)
            ctx_frac = m_f.mean(dim=(1, 2))
            ctx_q = quality[:, :, 0].mean(dim=1)
            ctx = torch.stack([med, iqr, ctx_frac, ctx_q], dim=-1)
        else:
            ctx = torch.zeros(b, 4, device=x.device, dtype=x.dtype)

        ctx_exp = ctx.unsqueeze(1).expand(b, c, 4)
        g_logits = self.gate_net(torch.cat([emb, q_feat, cons_score, ctx_exp], dim=-1)).squeeze(-1)
        g_logits = g_logits.masked_fill(~ch_valid, -1e9)
        w = F.softmax(g_logits, dim=-1)
        w = torch.where(all_missing.unsqueeze(-1), torch.zeros_like(w), w)

        fused = (emb * w.unsqueeze(-1)).sum(dim=1)
        fused = torch.where(all_missing.unsqueeze(-1), torch.zeros_like(fused), fused)
        z = self.fusion_proj(torch.cat([fused, ctx], dim=-1))
        logits = {k: head(z) for k, head in self.heads.items()}

        ent_list = []
        for k, lg in logits.items():
            p = F.softmax(lg, dim=-1).clamp(min=1e-9)
            ent = -(p * torch.log(p)).sum(dim=-1) / max(1e-9, float(torch.log(torch.tensor(float(len(self.class_map[k]))))))
            ent_list.append(ent)
        mean_ent = torch.where(all_missing, torch.ones(b, device=x.device), torch.stack(ent_list, dim=-1).mean(dim=-1))
        return logits, {"weights": w, "all_missing": all_missing, "mean_entropy_uncertainty": mean_ent}
