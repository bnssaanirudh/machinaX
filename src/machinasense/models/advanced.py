"""Advanced research architectures: multirate stems, SSL, sensor graph, causal state (C62, C63, C66, C67, C68)."""

from __future__ import annotations

import torch
import torch.nn as nn
import torch.nn.functional as F


class MultirateStemEncoder(nn.Module):
    """Per-rate convolutional stems with masked temporal pooling on native rates (C62).

    Accepts ``signals`` dict ``{ch: (B, L_ch)}`` and ``masks`` dict ``{ch: (B, L_ch)}`` directly
    at native acquisition rates (100 Hz, 10 Hz, 1 Hz) — strictly no future leakage.
    """

    expects_multirate_dict = True

    def __init__(
        self,
        channel_groups_by_rate: dict[str, list[str]],
        class_map: dict[str, list[str]],
        stem_dim: int = 24,
        dropout: float = 0.15,
    ) -> None:
        super().__init__()
        self.channel_groups_by_rate = {k: list(v) for k, v in channel_groups_by_rate.items()}
        self.class_map = {k: list(v) for k, v in class_map.items()}
        self.components = list(class_map.keys())
        self.stems = nn.ModuleDict()
        for rate_key, chs in self.channel_groups_by_rate.items():
            c_in = 2 * len(chs)
            if "100" in rate_key:
                k, s = 9, 4
            elif "10" in rate_key:
                k, s = 5, 2
            else:
                k, s = 3, 1
            self.stems[rate_key] = nn.Sequential(
                nn.Conv1d(c_in, stem_dim, kernel_size=k, stride=s, padding=k // 2),
                nn.BatchNorm1d(stem_dim),
                nn.GELU(),
                nn.Conv1d(stem_dim, stem_dim, kernel_size=3, padding=1),
                nn.GELU(),
            )
        total_dim = stem_dim * len(self.channel_groups_by_rate) * 2
        self.shared = nn.Sequential(
            nn.Linear(total_dim, 48),
            nn.LayerNorm(48),
            nn.GELU(),
            nn.Dropout(dropout),
        )
        self.heads = nn.ModuleDict(
            {c: nn.Linear(48, len(cls)) for c, cls in self.class_map.items()}
        )

    def encode(
        self,
        signals: dict[str, torch.Tensor],
        masks: dict[str, torch.Tensor],
    ) -> torch.Tensor:
        pooled_parts: list[torch.Tensor] = []
        for rate_key, chs in self.channel_groups_by_rate.items():
            xs = [signals[ch] for ch in chs]
            ms = [masks[ch].to(dtype=xs[0].dtype) for ch in chs]
            x_clean = [torch.where(m > 0.5, x, torch.zeros_like(x)) for x, m in zip(xs, ms, strict=True)]
            inp = torch.stack(x_clean + ms, dim=1)  # (B, 2*C_r, L_r)
            h = self.stems[rate_key](inp)  # (B, D, L')
            # Conservative downsampled mask for masked mean pooling
            m_stack = torch.stack(ms, dim=1).amax(dim=1, keepdim=True)  # (B, 1, L_r)
            m_ds = F.adaptive_avg_pool1d(m_stack, h.shape[-1])
            m_bin = (m_ds > 0.1).to(dtype=h.dtype)
            denom = m_bin.sum(dim=-1).clamp(min=1.0)
            h_mean = (h * m_bin).sum(dim=-1) / denom
            h_max = torch.where(m_bin > 0.5, h, torch.full_like(h, -1e4)).amax(dim=-1)
            any_valid = (m_bin.sum(dim=-1) > 0.5).to(dtype=h.dtype)
            h_max = h_max * any_valid
            pooled_parts.extend([h_mean, h_max])
        return self.shared(torch.cat(pooled_parts, dim=-1))

    def forward(
        self,
        signals: dict[str, torch.Tensor],
        masks: dict[str, torch.Tensor],
    ) -> dict[str, torch.Tensor]:
        emb = self.encode(signals, masks)
        return {c: head(emb) for c, head in self.heads.items()}

    def count_parameters(self) -> int:
        return sum(p.numel() for p in self.parameters() if p.requires_grad)


class MaskedSignalAutoencoderSSL(nn.Module):
    """Compact train-only masked-time reconstruction pretraining model (C63)."""

    def __init__(self, in_channels: int, hidden_dim: int = 32) -> None:
        super().__init__()
        self.in_channels = in_channels
        self.encoder = nn.Sequential(
            nn.Conv1d(in_channels * 2, hidden_dim, kernel_size=5, padding=2),
            nn.GELU(),
            nn.Conv1d(hidden_dim, hidden_dim, kernel_size=3, padding=1),
            nn.GELU(),
        )
        self.decoder = nn.Sequential(
            nn.Conv1d(hidden_dim, hidden_dim, kernel_size=3, padding=1),
            nn.GELU(),
            nn.Conv1d(hidden_dim, in_channels, kernel_size=1),
        )

    def pretrain_loss(
        self,
        x: torch.Tensor,
        mask: torch.Tensor,
        *,
        drop_prob: float = 0.25,
        generator: torch.Generator | None = None,
    ) -> torch.Tensor:
        """Mask random valid elements and reconstruct strictly on valid masked targets."""
        valid = mask.bool() & torch.isfinite(x)
        rand = torch.rand(x.shape, generator=generator, device=x.device)
        artificial_drop = (rand < drop_prob) & valid
        kept_mask = valid & (~artificial_drop)
        x_in = torch.where(kept_mask, x, torch.zeros_like(x))
        inp = torch.cat([x_in, kept_mask.to(dtype=x.dtype)], dim=1)
        recon = self.decoder(self.encoder(inp))
        if artificial_drop.any():
            return F.mse_loss(recon[artificial_drop], x[artificial_drop])
        return F.mse_loss(recon[valid], x[valid]) if valid.any() else torch.zeros((), device=x.device)

    def extract_embedding(self, x: torch.Tensor, mask: torch.Tensor) -> torch.Tensor:
        m_f = mask.to(dtype=x.dtype)
        x_c = torch.where(m_f > 0.5, x, torch.zeros_like(x))
        h = self.encoder(torch.cat([x_c, m_f], dim=1))
        return h.mean(dim=-1)


class MaskAwareSensorGraphModel(nn.Module):
    """Mask-aware sensor graph message passing using documented heuristic adjacency (C66).

    Satisfies exact node-permutation equivariance when adjacency is permuted identically
    (shared node encoder and shared message passing weights). NOT a causal graph claim.
    """

    def __init__(
        self,
        adjacency: torch.Tensor,
        class_map: dict[str, list[str]],
        emb_dim: int = 20,
        dropout: float = 0.15,
    ) -> None:
        super().__init__()
        self.n_nodes = int(adjacency.shape[0])
        if adjacency.shape != (self.n_nodes, self.n_nodes):
            raise ValueError("Adjacency must be square (C, C)")
        self.register_buffer("adjacency", adjacency.float())
        self.class_map = {k: list(v) for k, v in class_map.items()}
        self.components = list(class_map.keys())
        # Shared per-node encoder guarantees permutation equivariance
        self.node_enc = nn.Sequential(
            nn.Conv1d(2, emb_dim, kernel_size=5, padding=2),
            nn.GELU(),
            nn.AdaptiveAvgPool1d(1),
        )
        self.msg_lin = nn.Linear(emb_dim, emb_dim)
        self.self_lin = nn.Linear(emb_dim, emb_dim)
        self.norm = nn.LayerNorm(emb_dim)
        self.drop = nn.Dropout(dropout)
        self.heads = nn.ModuleDict(
            {c: nn.Linear(emb_dim, len(cls)) for c, cls in self.class_map.items()}
        )

    def message_pass(
        self,
        x: torch.Tensor,
        mask: torch.Tensor,
        adjacency_override: torch.Tensor | None = None,
    ) -> tuple[torch.Tensor, torch.Tensor]:
        bsz, n_ch, length = x.shape
        m_bool = mask.bool() & torch.isfinite(x)
        node_valid = m_bool.any(dim=-1).to(dtype=x.dtype)  # (B, C)
        x_c = torch.where(m_bool, x, torch.zeros_like(x))
        inp = torch.stack([x_c, m_bool.to(dtype=x.dtype)], dim=2).reshape(bsz * n_ch, 2, length)
        h = self.node_enc(inp).reshape(bsz, n_ch, -1)  # (B, C, D)
        h = h * node_valid.unsqueeze(-1)

        adj_buf: torch.Tensor = adjacency_override if adjacency_override is not None else self.adjacency  # type: ignore[assignment]
        adj = adj_buf.to(dtype=x.dtype)
        # Mask columns corresponding to missing sender nodes before row normalization
        w = adj.unsqueeze(0) * node_valid.unsqueeze(1)  # (B, C_dst, C_src)
        deg = w.sum(dim=-1, keepdim=True).clamp(min=1.0)
        w_norm = w / deg
        neigh = torch.bmm(w_norm, self.msg_lin(h))
        h_upd = F.gelu(self.norm(self.self_lin(h) + neigh)) * node_valid.unsqueeze(-1)

        denom = node_valid.sum(dim=1, keepdim=True).clamp(min=1.0)
        graph_emb = h_upd.sum(dim=1) / denom
        return h_upd, self.drop(graph_emb)

    def forward(
        self,
        x: torch.Tensor,
        mask: torch.Tensor | None = None,
    ) -> dict[str, torch.Tensor]:
        m = torch.ones_like(x, dtype=torch.bool) if mask is None else mask
        _, g = self.message_pass(x, m)
        return {c: head(g) for c, head in self.heads.items()}

    def count_parameters(self) -> int:
        return sum(p.numel() for p in self.parameters() if p.requires_grad)


def build_subsystem_adjacency(
    channel_order: tuple[str, ...],
    subsystem_map: dict[str, str],
) -> torch.Tensor:
    """Build documented symmetric heuristic rig-subsystem adjacency (with self-loops)."""
    n = len(channel_order)
    adj = torch.eye(n, dtype=torch.float32)
    for i, ca in enumerate(channel_order):
        for j, cb in enumerate(channel_order):
            if subsystem_map.get(ca) == subsystem_map.get(cb):
                adj[i, j] = 1.0
    return adj


class ContextReliabilityHead(nn.Module):
    """Decision-time context-conditioned channel reliability head (C67)."""

    def __init__(self, quality_dim: int = 6, context_dim: int = 4, hidden_dim: int = 16) -> None:
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(quality_dim + context_dim, hidden_dim),
            nn.GELU(),
            nn.Linear(hidden_dim, 1),
            nn.Sigmoid(),
        )

    def forward(self, quality: torch.Tensor, context: torch.Tensor) -> torch.Tensor:
        # quality: (B, C, Q), context: (B, K) known at decision time ONLY
        ctx_exp = context.unsqueeze(1).expand(-1, quality.shape[1], -1)
        return self.net(torch.cat([quality, ctx_exp], dim=-1)).squeeze(-1)


class CausalEMAState:
    """Causal exponential moving average smoothing logits with strict run/asset resets (C68)."""

    def __init__(self, alpha: float = 0.5) -> None:
        if not (0.0 < alpha <= 1.0):
            raise ValueError("alpha must be in (0, 1]")
        self.alpha = alpha
        self._state: dict[str, dict[str, torch.Tensor]] = {}

    def reset(self, run_or_asset_id: str | None = None) -> None:
        if run_or_asset_id is None:
            self._state.clear()
        else:
            self._state.pop(run_or_asset_id, None)

    def update(self, run_or_asset_id: str, probs_by_comp: dict[str, torch.Tensor]) -> dict[str, torch.Tensor]:
        prev = self._state.get(run_or_asset_id)
        if prev is None:
            nxt = {k: v.detach().clone() for k, v in probs_by_comp.items()}
        else:
            nxt = {
                k: self.alpha * v.detach() + (1.0 - self.alpha) * prev[k]
                for k, v in probs_by_comp.items()
            }
        self._state[run_or_asset_id] = nxt
        return nxt
