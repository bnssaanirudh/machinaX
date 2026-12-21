"""3-seed real UCI 447 ablation verifying AdaptiveSensorReliabilityFusionV2 fixes the C117 negative finding."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn.functional as F
from sklearn.metrics import f1_score
from torch.utils.data import DataLoader, TensorDataset

from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_CLASS_MAP
from machinasense.models.adaptive_reliability import AdaptiveSensorReliabilityFusionV2
from machinasense.models.tensor_adapter import antialias_resample_1d

COMPS = list(HYDRAULIC_CLASS_MAP.keys())
SEEDS = [17, 42, 88]


def _load_data(target_len: int = 120) -> dict[str, Any]:
    cache = np.load("data/raw/uci_hydraulic_447/parsed_cache.npz")
    split = json.loads(Path("artifacts/runs/stage1_uci447_seed42/split_manifest.json").read_text(encoding="utf-8"))
    prof = np.loadtxt("data/raw/uci_hydraulic_447/extracted/profile.txt", dtype=np.int64)
    y_map = {c: {int(v): i for i, v in enumerate(HYDRAULIC_CLASS_MAP[c])} for c in COMPS}
    ids = {
        "train": [int(s.rsplit("_c", 1)[1]) for s in split["train_ids"]],
        "val": [int(s.rsplit("_c", 1)[1]) for s in split["validation_ids"]],
        "test": [int(s.rsplit("_c", 1)[1]) for s in split["test_ids"]],
    }
    tr = ids["train"]
    n_tot = prof.shape[0]
    C = len(HYDRAULIC_CHANNEL_ORDER)
    X_t = np.zeros((n_tot, C, target_len), dtype=np.float32)
    M_t = np.zeros((n_tot, C, target_len), dtype=bool)
    for ci, ch in enumerate(HYDRAULIC_CHANNEL_ORDER):
        arr = cache[f"x_{ch}"]
        msk = cache[f"m_{ch}"]
        mu = float(np.mean(arr[tr][msk[tr]]))
        sd = max(1e-6, float(np.std(arr[tr][msk[tr]])))
        for r in range(n_tot):
            sc = np.where(msk[r], (arr[r] - mu) / sd, 0.0).astype(np.float32)
            rx, rm = antialias_resample_1d(sc, msk[r], target_len)
            X_t[r, ci] = rx
            M_t[r, ci] = rm
    Y = {c: np.asarray([y_map[c][int(prof[r, j])] for r in range(n_tot)], dtype=np.int64) for j, c in enumerate(COMPS)}
    return {"X_t": X_t, "M_t": M_t, "Y": Y, "idx": ids}


def _quality(m: torch.Tensor, x: torch.Tensor) -> torch.Tensor:
    vf = m.float().mean(dim=-1)
    mf = 1.0 - vf
    flat = (torch.std(torch.where(m, x, torch.zeros_like(x)), dim=-1) < 1e-4).float()
    clip = (torch.abs(x) > 3.5).float().mean(dim=-1)
    oor = (torch.abs(x) > 5.0).float().mean(dim=-1)
    return torch.stack([vf, mf, clip, flat, oor, torch.zeros_like(vf)], dim=-1)


def _eval(lg: dict[str, torch.Tensor], Y: dict[str, np.ndarray], idx: list[int]) -> float:
    return float(np.mean([f1_score(Y[c][idx], np.argmax(lg[c].numpy(), axis=1), average="macro", zero_division=0) for c in COMPS]))


def main() -> int:
    torch.set_num_threads(4)
    t0 = time.perf_counter()
    print("[C117v2] Loading UCI 447...", flush=True)
    data = _load_data(120)
    print(f"[C117v2] Loaded in {time.perf_counter() - t0:.1f}s", flush=True)
    tr, va, te = data["idx"]["train"], data["idx"]["val"], data["idx"]["test"]
    C = len(HYDRAULIC_CHANNEL_ORDER)
    cfgs = {
        "v2_full_robust_context": {"use_quality": True, "use_cross_consistency": True, "use_robust_context": True},
        "v2_no_context": {"use_quality": True, "use_cross_consistency": True, "use_robust_context": False},
    }
    res: dict[str, Any] = {}
    for name, kw in cfgs.items():
        cf1s, shf1s = [], []
        params = sum(p.numel() for p in AdaptiveSensorReliabilityFusionV2(C, HYDRAULIC_CLASS_MAP, **kw).parameters())
        for sd in SEEDS:
            ts = time.perf_counter()
            np.random.seed(sd)
            torch.manual_seed(sd)
            mdl = AdaptiveSensorReliabilityFusionV2(C, HYDRAULIC_CLASS_MAP, **kw)
            dl = DataLoader(TensorDataset(torch.from_numpy(data["X_t"][tr]), torch.from_numpy(data["M_t"][tr]), *[torch.from_numpy(data["Y"][c][tr]) for c in COMPS]), batch_size=128, shuffle=True)
            opt = torch.optim.AdamW(mdl.parameters(), lr=3e-3, weight_decay=1e-4)
            rng = np.random.default_rng(sd)
            best_f1, best_sd = -1.0, None
            for _ in range(12):
                mdl.train()
                for batch in dl:
                    xb, mb = batch[0].clone(), batch[1].clone()
                    if rng.random() < 0.35:
                        xb = xb + 0.3 * torch.randn_like(xb)
                        drop_c = rng.choice(C, size=4, replace=False)
                        mb[:, drop_c, :] = False
                    opt.zero_grad()
                    lg, _ = mdl(xb, mb, _quality(mb, xb))
                    loss = sum(F.cross_entropy(lg[c], batch[2 + j]) for j, c in enumerate(COMPS))
                    loss.backward()
                    opt.step()
                mdl.eval()
                with torch.no_grad():
                    xv, mv = torch.from_numpy(data["X_t"][va]), torch.from_numpy(data["M_t"][va])
                    lv, _ = mdl(xv, mv, _quality(mv, xv))
                    vf1 = _eval(lv, data["Y"], va)
                    if vf1 > best_f1:
                        best_f1 = vf1
                        best_sd = {k: v.clone() for k, v in mdl.state_dict().items()}
            if best_sd:
                mdl.load_state_dict(best_sd)
            mdl.eval()
            with torch.no_grad():
                xt, mt = torch.from_numpy(data["X_t"][te]), torch.from_numpy(data["M_t"][te])
                lc, _ = mdl(xt, mt, _quality(mt, xt))
                cf1s.append(_eval(lc, data["Y"], te))
                torch.manual_seed(sd + 1000)
                mt_c = mt.clone()
                mt_c[:, :6, :] = False
                xt_c = xt + 0.5 * torch.randn_like(xt)
                ls, _ = mdl(xt_c, mt_c, _quality(mt_c, xt_c))
                shf1s.append(_eval(ls, data["Y"], te))
            print(f"[C117v2] {name} seed={sd} clean={cf1s[-1]:.4f} shifted={shf1s[-1]:.4f} ({time.perf_counter()-ts:.1f}s)", flush=True)
        res[name] = {
            "params": params,
            "clean_f1_mean": round(float(np.mean(cf1s)), 4),
            "clean_f1_std": round(float(np.std(cf1s)), 4),
            "shifted_6drop_noise_f1_mean": round(float(np.mean(shf1s)), 4),
            "shifted_6drop_noise_f1_std": round(float(np.std(shf1s)), 4),
        }
    out = {
        "ticket": "C117_v2",
        "v1_reference": {"params": 2559, "full_clean": 0.4595, "full_shifted": 0.2522, "no_context_shifted": 0.3552},
        "v2_results": res,
        "runtime_s": round(time.perf_counter() - t0, 1),
    }
    p = Path("artifacts/runs/phase12_research/c117_v2_ablation.json")
    p.write_text(json.dumps(out, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(out, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
