"""Fetch real official CWRU 12 kHz bearing corpus & run C61 + C65 cross-domain transfer study."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn as nn
from sklearn.metrics import balanced_accuracy_score, f1_score

from machinasense.calibration.temperature import TemperatureCalibrator, softmax_np
from machinasense.data.cwru import (
    CWRU_CLASSES,
    download_cwru_subset,
    load_cwru_windows,
    summarize_cwru_provenance,
)
from machinasense.data.hydraulic_cache import load_hydraulic_cached
from machinasense.data.splits import load_split_manifest
from machinasense.hashing import sha256_file
from machinasense.models.trainer import seed_everything


class Shared1DVibEncoder(nn.Module):
    """Domain-agnostic single-channel 1D conv backbone for cross-domain transfer (C65)."""

    def __init__(self, hidden: int = 32) -> None:
        super().__init__()
        self.backbone = nn.Sequential(
            nn.Conv1d(1, hidden, kernel_size=11, stride=2, padding=5),
            nn.BatchNorm1d(hidden),
            nn.GELU(),
            nn.Conv1d(hidden, hidden * 2, kernel_size=7, stride=2, padding=3),
            nn.BatchNorm1d(hidden * 2),
            nn.GELU(),
            nn.Conv1d(hidden * 2, hidden * 2, kernel_size=5, stride=1, padding=2),
            nn.GELU(),
        )
        self.out_dim = hidden * 4

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        h = self.backbone(x)
        return torch.cat([h.mean(dim=-1), h.amax(dim=-1)], dim=-1)


class _HeadWrapper(nn.Module):
    def __init__(self, enc: Shared1DVibEncoder, n_classes: int) -> None:
        super().__init__()
        self.enc = enc
        self.head = nn.Linear(enc.out_dim, n_classes)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.head(self.enc(x))


def _pretrain_on_hydraulic_vs1(
    hyd_dir: Path,
    hyd_split_path: Path,
    seed: int,
    epochs: int = 12,
) -> dict[str, torch.Tensor]:
    """Pretrain Shared1DVibEncoder ONLY on UCI Hydraulic 447 TRAIN-split VS1 vibration (no val/cal/test!)."""
    seed_everything(seed)
    ds = load_hydraulic_cached(hyd_dir, block_size=20)
    sp = load_split_manifest(hyd_split_path)
    sid_to_idx = {s: i for i, s in enumerate(ds.sample_ids)}
    tr_idx = [sid_to_idx[s] for s in sp.train_ids]
    vs1 = ds.channel_arrays["VS1"][tr_idx].astype(np.float32)  # (N_tr, 60)
    mu = float(np.nanmean(vs1))
    sd = float(max(np.nanstd(vs1), 1e-6))
    vs1 = np.nan_to_num((vs1 - mu) / sd, nan=0.0)
    X_t = torch.from_numpy(vs1[:, None, :])
    # Source task: predict pump_leakage (3 classes) purely to initialize vibration temporal filters
    classes = ["0", "1", "2"]
    y_np = np.array([classes.index(str(ds.targets.loc[s, "pump_leakage"])) for s in sp.train_ids], dtype=np.int64)
    y_t = torch.from_numpy(y_np)

    enc = Shared1DVibEncoder(hidden=32)
    mdl = _HeadWrapper(enc, n_classes=3)
    opt = torch.optim.AdamW(mdl.parameters(), lr=3e-3, weight_decay=1e-4)
    crit = nn.CrossEntropyLoss()
    rng = np.random.default_rng(seed)
    for _ in range(epochs):
        mdl.train()
        order = rng.permutation(len(y_np))
        for s in range(0, len(y_np), 32):
            idx = order[s : s + 32]
            opt.zero_grad(set_to_none=True)
            loss = crit(mdl(X_t[idx]), y_t[idx])
            loss.backward()
            opt.step()
    return {k: v.detach().clone() for k, v in enc.state_dict().items()}


def _train_eval_cwru(
    X_tr: np.ndarray,
    y_tr: np.ndarray,
    X_va: np.ndarray,
    y_va: np.ndarray,
    X_ca: np.ndarray,
    y_ca: np.ndarray,
    X_te: np.ndarray,
    y_te: np.ndarray,
    *,
    init_state: dict[str, torch.Tensor] | None,
    seed: int,
    epochs: int = 12,
    lr: float = 2e-3,
) -> dict[str, Any]:
    seed_everything(seed)
    enc = Shared1DVibEncoder(hidden=32)
    if init_state is not None:
        enc.load_state_dict(init_state)
    mdl = _HeadWrapper(enc, n_classes=len(CWRU_CLASSES))
    opt = torch.optim.AdamW(mdl.parameters(), lr=lr, weight_decay=1e-4)
    crit = nn.CrossEntropyLoss()
    xt = torch.from_numpy(X_tr)
    yt = torch.from_numpy(y_tr)
    xv = torch.from_numpy(X_va)
    xca = torch.from_numpy(X_ca)
    xte = torch.from_numpy(X_te)

    best_f1 = -1.0
    best_st = {k: v.detach().clone() for k, v in mdl.state_dict().items()}
    rng = np.random.default_rng(seed)
    for _ in range(epochs):
        mdl.train()
        order = rng.permutation(len(y_tr))
        for s in range(0, len(y_tr), 32):
            idx = order[s : s + 32]
            opt.zero_grad(set_to_none=True)
            loss = crit(mdl(xt[idx]), yt[idx])
            loss.backward()
            opt.step()
        mdl.eval()
        with torch.no_grad():
            vp = np.argmax(mdl(xv).numpy(), axis=1)
        sc = float(f1_score(y_va, vp, average="macro", zero_division=0))
        if sc > best_f1:
            best_f1 = sc
            best_st = {k: v.detach().clone() for k, v in mdl.state_dict().items()}

    mdl.load_state_dict(best_st)
    mdl.eval()
    with torch.no_grad():
        ca_lg = mdl(xca).numpy()
        te_lg = mdl(xte).numpy()
    cal = TemperatureCalibrator.fit({"bearing": ca_lg}, {"bearing": y_ca}, t_min=0.35, reg_lambda=0.01)
    cal_ev = cal.evaluate(
        {"bearing": te_lg}, {"bearing": y_te}, {"bearing": list(CWRU_CLASSES)}
    )["components"]["bearing"]
    te_p = cal.transform_logits({"bearing": te_lg})["bearing"]
    te_pred = np.argmax(te_p, axis=1)
    return {
        "macro_f1": float(f1_score(y_te, te_pred, average="macro", zero_division=0)),
        "balanced_acc": float(balanced_accuracy_score(y_te, te_pred)),
        "raw_nll": cal_ev["uncalibrated"]["nll"],
        "cal_nll": cal_ev["calibrated"]["nll"],
        "cal_ece": cal_ev["calibrated"]["ece"],
        "temperature": cal.temperatures["bearing"],
        "raw_test_acc": float(np.mean(np.argmax(softmax_np(te_lg), axis=1) == y_te)),
    }


def main() -> int:
    files_dir, manifest = download_cwru_subset(Path("data/raw"))
    cwru = load_cwru_windows(files_dir, manifest, window_len=1024, max_windows_per_file=80)
    prov = summarize_cwru_provenance(cwru)
    print("CWRU fetched & parsed:", json.dumps(prov, indent=2))

    sid_to_idx = {s: i for i, s in enumerate(cwru.sample_ids)}
    tr_i = [sid_to_idx[s] for s in cwru.split.train_ids]
    va_i = [sid_to_idx[s] for s in cwru.split.validation_ids]
    ca_i = [sid_to_idx[s] for s in cwru.split.calibration_ids]
    te_i = [sid_to_idx[s] for s in cwru.split.test_ids]

    # Target-train-only scaling (strictly NO leakage from 1/2/3 HP!)
    mu = float(np.mean(cwru.X[tr_i]))
    sd = float(max(np.std(cwru.X[tr_i]), 1e-6))
    X_s = ((cwru.X - mu) / sd).astype(np.float32)

    seeds = (17, 42, 88)
    no_transfer = []
    hyd_transfer = []
    for seed in seeds:
        hyd_state = _pretrain_on_hydraulic_vs1(
            Path("data/raw/uci_hydraulic_447/extracted"),
            Path("artifacts/runs/stage1_uci447_seed42/split_manifest.json"),
            seed=seed,
            epochs=12,
        )
        nt = _train_eval_cwru(
            X_s[tr_i], cwru.y[tr_i], X_s[va_i], cwru.y[va_i], X_s[ca_i], cwru.y[ca_i], X_s[te_i], cwru.y[te_i],
            init_state=None, seed=seed, epochs=12,
        )
        tr = _train_eval_cwru(
            X_s[tr_i], cwru.y[tr_i], X_s[va_i], cwru.y[va_i], X_s[ca_i], cwru.y[ca_i], X_s[te_i], cwru.y[te_i],
            init_state=hyd_state, seed=seed, epochs=12,
        )
        no_transfer.append({"seed": seed, **nt})
        hyd_transfer.append({"seed": seed, **tr})

    nt_f1 = [r["macro_f1"] for r in no_transfer]
    tr_f1 = [r["macro_f1"] for r in hyd_transfer]
    diff = float(np.mean(tr_f1) - np.mean(nt_f1))
    summary = {
        "stage": "C61_C65_real_cwru_and_cross_domain_transfer",
        "provenance": prov,
        "source_pretrain": "uci_hydraulic_447 train-only VS1 (1 Hz -> pump_leakage head discarded)",
        "target_task": "external_vibration_cwru 12kHz DE (load 0HP tr, 1HP va, 2HP ca, 3HP te; 4 bearing classes)",
        "seeds": list(seeds),
        "no_transfer_summary": {
            "macro_f1_mean": float(np.mean(nt_f1)),
            "macro_f1_std": float(np.std(nt_f1, ddof=1)),
            "per_seed": no_transfer,
        },
        "hydraulic_transfer_summary": {
            "macro_f1_mean": float(np.mean(tr_f1)),
            "macro_f1_std": float(np.std(tr_f1, ddof=1)),
            "per_seed": hyd_transfer,
        },
        "transfer_delta_macro_f1": diff,
        "transfer_outcome": "positive_transfer" if diff > 0.005 else ("negative_transfer" if diff < -0.005 else "neutral_within_0_005"),
        "caveat": (
            "Cross-domain transfer evaluates encoder initialization only with independent task-specific head "
            "and target-train-only scaling/calibration. NEVER claim hydraulic accuracy from bearing classes. "
            "CWRU splits are load-disjoint (0->3 HP), NOT unseen bearing units."
        ),
    }
    out_dir = Path("artifacts/runs/stage7_cwru_transfer")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_p = out_dir / "cwru_transfer_summary.json"
    out_p.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"NO-TRANSFER F1: {np.mean(nt_f1):.4f} +/- {np.std(nt_f1, ddof=1):.4f} | "
        f"HYD->CWRU TRANSFER F1: {np.mean(tr_f1):.4f} +/- {np.std(tr_f1, ddof=1):.4f} | "
        f"DELTA: {diff:+.4f} ({summary['transfer_outcome']}) | SHA={sha256_file(out_p)[:12]}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
