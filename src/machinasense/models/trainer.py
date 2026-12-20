"""Seeded PyTorch trainer with val macro-F1 early stopping, checkpoint/restart, and CPU/GPU profiling (C15)."""

from __future__ import annotations

import contextlib
import math
import random
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn as nn
from sklearn.metrics import f1_score
from torch.utils.data import DataLoader

from machinasense.models.losses import IGNORE_LABEL_INDEX, MaskedMultiTaskLoss


def seed_everything(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)
    with contextlib.suppress(Exception):
        torch.use_deterministic_algorithms(True, warn_only=True)


@dataclass
class TrainConfig:
    epochs: int = 25
    lr: float = 2e-3
    weight_decay: float = 1e-4
    patience: int = 7
    seed: int = 42
    device: str = "cpu"
    grad_clip: float = 2.0


@dataclass
class TrainResult:
    best_epoch: int
    best_val_macro_f1: float
    total_time_s: float
    history: list[dict[str, Any]] = field(default_factory=list)
    best_checkpoint_path: str = ""
    last_checkpoint_path: str = ""


def _forward_batch(model: nn.Module, batch: Any, device: torch.device) -> dict[str, torch.Tensor]:
    if getattr(model, "expects_multirate_dict", False):
        sig = {k: v.to(device) for k, v in batch.signals.items()}
        msk = {k: v.to(device) for k, v in batch.masks.items()}
        return model(sig, msk)
    x = batch.stacked_signal.to(device)
    m = batch.stacked_mask.to(device) if batch.stacked_mask is not None else None
    return model(x, m)


@torch.no_grad()
def predict_loader(
    model: nn.Module,
    loader: DataLoader[Any],
    class_map: dict[str, list[str]],
    device: str = "cpu",
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray], dict[str, np.ndarray], list[str], float]:
    """Return logits, probabilities, targets, sample_ids, and mean ms/sample."""
    dev = torch.device(device)
    model.eval()
    model.to(dev)
    comps = list(class_map.keys())
    logits_buf: dict[str, list[np.ndarray]] = {c: [] for c in comps}
    tgts_buf: dict[str, list[np.ndarray]] = {c: [] for c in comps}
    sids: list[str] = []

    t0 = time.perf_counter()
    for batch in loader:
        lg = _forward_batch(model, batch, dev)
        for c in comps:
            logits_buf[c].append(lg[c].detach().cpu().numpy())
            tgts_buf[c].append(batch.targets[c].detach().cpu().numpy())
        sids.extend(batch.sample_ids)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    logits_np = {c: np.concatenate(logits_buf[c], axis=0) for c in comps}
    tgts_np = {c: np.concatenate(tgts_buf[c], axis=0) for c in comps}
    probs_np: dict[str, np.ndarray] = {}
    for c in comps:
        z = logits_np[c] - logits_np[c].max(axis=1, keepdims=True)
        e = np.exp(z)
        probs_np[c] = e / np.clip(e.sum(axis=1, keepdims=True), 1e-12, None)
    return logits_np, probs_np, tgts_np, sids, elapsed_ms / max(1, len(sids))


def _mean_macro_f1(
    probs: dict[str, np.ndarray],
    tgts: dict[str, np.ndarray],
    components: list[str],
) -> tuple[float, dict[str, float]]:
    per_head: dict[str, float] = {}
    for c in components:
        yt = tgts[c]
        valid = yt != IGNORE_LABEL_INDEX
        if not valid.any():
            per_head[c] = 0.0
            continue
        yp = np.argmax(probs[c][valid], axis=1)
        per_head[c] = float(f1_score(yt[valid], yp, average="macro", zero_division=0))
    return float(np.mean(list(per_head.values()))), per_head


def train_multitask_model(
    model: nn.Module,
    train_loader: DataLoader[Any],
    val_loader: DataLoader[Any],
    criterion: MaskedMultiTaskLoss,
    class_map: dict[str, list[str]],
    cfg: TrainConfig,
    checkpoint_dir: Path,
    *,
    resume_from: Path | None = None,
) -> TrainResult:
    """Seeded multi-task training loop with finite-loss guard and checkpoint/restart."""
    seed_everything(cfg.seed)
    dev = torch.device(cfg.device)
    model.to(dev)
    criterion.to(dev)
    components = list(class_map.keys())
    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    best_path = checkpoint_dir / "best.pt"
    last_path = checkpoint_dir / "last.pt"

    optimizer = torch.optim.AdamW(model.parameters(), lr=cfg.lr, weight_decay=cfg.weight_decay)
    start_epoch = 1
    best_val_f1 = -1.0
    best_epoch = 0
    bad_epochs = 0
    history: list[dict[str, Any]] = []

    if resume_from is not None and resume_from.is_file():
        ckpt = torch.load(resume_from, map_location=dev, weights_only=False)
        model.load_state_dict(ckpt["model_state"])
        optimizer.load_state_dict(ckpt["optimizer_state"])
        start_epoch = int(ckpt["epoch"]) + 1
        best_val_f1 = float(ckpt["best_val_f1"])
        best_epoch = int(ckpt["best_epoch"])
        history = list(ckpt.get("history", []))

    t_start = time.perf_counter()
    for epoch in range(start_epoch, cfg.epochs + 1):
        model.train()
        ep_loss = 0.0
        ep_head_loss = {c: 0.0 for c in components}
        n_batches = 0

        for batch in train_loader:
            optimizer.zero_grad(set_to_none=True)
            logits = _forward_batch(model, batch, dev)
            tgts = {c: batch.targets[c].to(dev) for c in components}
            loss, head_losses = criterion(logits, tgts)
            loss_val = float(loss.detach().cpu().item())
            if not math.isfinite(loss_val):
                raise FloatingPointError(f"Non-finite training loss at epoch {epoch}: {loss_val}")
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), cfg.grad_clip)
            optimizer.step()

            ep_loss += loss_val
            for c in components:
                ep_head_loss[c] += head_losses.get(c, 0.0)
            n_batches += 1

        avg_loss = ep_loss / max(1, n_batches)
        avg_heads = {c: ep_head_loss[c] / max(1, n_batches) for c in components}

        _, val_probs, val_tgts, _, val_ms = predict_loader(model, val_loader, class_map, device=cfg.device)
        val_macro, val_heads = _mean_macro_f1(val_probs, val_tgts, components)

        row = {
            "epoch": epoch,
            "train_loss": avg_loss,
            "train_head_loss": avg_heads,
            "val_mean_macro_f1": val_macro,
            "val_head_macro_f1": val_heads,
            "val_ms_per_sample": val_ms,
        }
        history.append(row)

        state = {
            "epoch": epoch,
            "model_state": model.state_dict(),
            "optimizer_state": optimizer.state_dict(),
            "best_val_f1": best_val_f1,
            "best_epoch": best_epoch,
            "seed": cfg.seed,
            "history": history,
        }
        if val_macro > best_val_f1:
            best_val_f1 = val_macro
            best_epoch = epoch
            bad_epochs = 0
            state["best_val_f1"] = best_val_f1
            state["best_epoch"] = best_epoch
            torch.save(state, best_path)
        else:
            bad_epochs += 1

        torch.save(state, last_path)
        if bad_epochs >= cfg.patience:
            break

    # Restore best weights
    if best_path.is_file():
        best_ckpt = torch.load(best_path, map_location=dev, weights_only=False)
        model.load_state_dict(best_ckpt["model_state"])

    return TrainResult(
        best_epoch=best_epoch,
        best_val_macro_f1=best_val_f1,
        total_time_s=float(time.perf_counter() - t_start),
        history=history,
        best_checkpoint_path=str(best_path),
        last_checkpoint_path=str(last_path),
    )
