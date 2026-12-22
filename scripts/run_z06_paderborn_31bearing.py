"""Preregistered full Paderborn 31-bearing benchmark & Z11 fusion reliability study (Z06/Z11/C111/C120).

Follows docs/PADERBORN_31_PROTOCOL.md strictly (zero cross-bearing leakage, untouched confirmatory
real-damage test bearings, artificial->real domain shift, separate KB compound stress test,
val-only temperature scaling & selective threshold, matched 3-seed waveform fusion comparators).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn as nn
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import balanced_accuracy_score, confusion_matrix, f1_score
from sklearn.preprocessing import StandardScaler

try:
    from xgboost import XGBClassifier
except ImportError:
    XGBClassifier = None

SHARD_DIR = Path("data/raw/external_vibration_paderborn/shards_31")
PROTOCOL_PATH = Path("docs/PADERBORN_31_PROTOCOL.md")
OUT_DIR = Path("artifacts/qualification/qual_20261222_z01_z20/experiment_reports")
OUT_JSON = OUT_DIR / "z06_z11_paderborn_31_report.json"
RUN_DIR = Path("artifacts/runs/phase12_paderborn_31bearing")

SEEDS = (17, 42, 88)
CLASS_NAMES = ["healthy", "outer", "inner"]

# Exact Paderborn University taxonomy (31/32 bearings in Zenodo 15845309; KA08 absent)
HEALTHY = ["K001", "K002", "K003", "K004", "K005", "K006"]
REAL_OUTER = ["KA04", "KA15", "KA16", "KA22", "KA30"]
REAL_INNER = ["KI04", "KI14", "KI16", "KI17", "KI18", "KI21"]
COMPOUND_REAL = ["KB23", "KB24", "KB27"]
ART_OUTER = ["KA01", "KA03", "KA05", "KA06", "KA07", "KA09"]
ART_INNER = ["KI01", "KI03", "KI05", "KI07", "KI08"]

LABEL_MAP: dict[str, int] = {
    **{b: 0 for b in HEALTHY},
    **{b: 1 for b in REAL_OUTER + ART_OUTER},
    **{b: 2 for b in REAL_INNER + ART_INNER},
}

STUDY_A = {
    "train": ["K001", "K002", "KA04", "KA15", "KI04", "KI14"],
    "val": ["K004", "KA16", "KI16"],
    "test": ["K003", "K005", "K006", "KA22", "KA30", "KI17", "KI18", "KI21"],
}
STUDY_B = {
    "train": ["K001", "K002", "K003", *ART_OUTER, *ART_INNER],
    "val": ["K004", "KA04", "KA15", "KI04", "KI14"],
    "test": ["K005", "K006", "KA16", "KA22", "KA30", "KI16", "KI17", "KI18", "KI21"],
}


def _load_shards(bearings: list[str]) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    xs, ws, ys, bs, rs = [], [], [], [], []
    for b in bearings:
        p = SHARD_DIR / f"{b}.npz"
        if not p.exists():
            raise FileNotFoundError(f"Missing shard: {p}")
        with np.load(p, allow_pickle=False) as z:
            xs.append(z["X"].astype(np.float32))
            ws.append(z["W"].astype(np.float32))
            n = z["X"].shape[0]
            ys.append(np.full(n, LABEL_MAP.get(b, -1), dtype=np.int64))
            bs.append(np.asarray([b] * n))
            rs.append(z["regime"])
    return np.concatenate(xs), np.concatenate(ws), np.concatenate(ys), np.concatenate(bs), np.concatenate(rs)


def _fit_temp(logits: np.ndarray, y: np.ndarray) -> float:
    best_t, best_nll = 1.0, 1e9
    for t in np.geomspace(0.35, 6.0, 36):
        z = logits / t
        z -= z.max(axis=1, keepdims=True)
        p = np.exp(z)
        p /= np.sum(p, axis=1, keepdims=True)
        nll = float(-np.mean(np.log(np.clip(p[np.arange(len(y)), y], 1e-12, 1.0))))
        if nll < best_nll:
            best_nll, best_t = nll, float(t)
    return best_t


def _softmax(logits: np.ndarray, temp: float = 1.0) -> np.ndarray:
    z = logits / max(temp, 1e-4)
    z -= z.max(axis=1, keepdims=True)
    p = np.exp(z)
    return p / np.sum(p, axis=1, keepdims=True)


def _prob_to_logits(probs: np.ndarray) -> np.ndarray:
    return np.log(np.clip(probs, 1e-6, 1.0))


def _cal_metrics(probs: np.ndarray, y: np.ndarray) -> dict[str, float]:
    nll = float(-np.mean(np.log(np.clip(probs[np.arange(len(y)), y], 1e-12, 1.0))))
    onehot = np.eye(probs.shape[1])[y]
    brier = float(np.mean(np.sum((probs - onehot) ** 2, axis=1)))
    conf = probs.max(axis=1)
    pred = probs.argmax(axis=1)
    correct = (pred == y).astype(np.float64)
    ece = 0.0
    bins = np.linspace(0.0, 1.0, 11)
    for lo, hi in zip(bins[:-1], bins[1:], strict=True):
        m = (conf > lo) & (conf <= hi) if lo > 0 else (conf >= lo) & (conf <= hi)
        if np.any(m):
            ece += float(np.mean(m) * abs(np.mean(correct[m]) - np.mean(conf[m])))
    order = np.argsort(-conf)
    risks = 1.0 - correct[order]
    aurc = float(np.mean(np.cumsum(risks) / np.arange(1, len(risks) + 1)))
    return {"nll": round(nll, 4), "brier": round(brier, 4), "ece": round(ece, 4), "aurc": round(aurc, 4)}


def _per_bearing_acc(probs: np.ndarray, y: np.ndarray, bids: np.ndarray) -> dict[str, float]:
    pred = probs.argmax(axis=1)
    out = {}
    for b in sorted(set(bids.tolist())):
        m = bids == b
        out[str(b)] = round(float(np.mean(pred[m] == y[m])), 4)
    return out


def _bootstrap_f1_ci(probs: np.ndarray, y: np.ndarray, bids: np.ndarray, n_boot: int = 400, seed: int = 42) -> list[float]:
    rng = np.random.default_rng(seed)
    uniq = sorted(set(bids.tolist()))
    pred = probs.argmax(axis=1)
    f1s = []
    for _ in range(n_boot):
        pick = rng.choice(uniq, size=len(uniq), replace=True)
        idxs = np.concatenate([np.where(bids == b)[0] for b in pick])
        if len(set(y[idxs].tolist())) < 2:
            continue
        f1s.append(float(f1_score(y[idxs], pred[idxs], average="macro", zero_division=0)))
    if not f1s:
        return [0.0, 0.0]
    return [round(float(np.percentile(f1s, 2.5)), 4), round(float(np.percentile(f1s, 97.5)), 4)]


def _train_mlp(x_tr: np.ndarray, y_tr: np.ndarray, x_va: np.ndarray, y_va: np.ndarray, x_te: np.ndarray, seed: int) -> tuple[np.ndarray, np.ndarray]:
    torch.manual_seed(seed)
    mdl = nn.Sequential(
        nn.Linear(x_tr.shape[1], 64), nn.ReLU(), nn.Dropout(0.35),
        nn.Linear(64, 32), nn.ReLU(), nn.Dropout(0.25),
        nn.Linear(32, 3),
    )
    opt = torch.optim.AdamW(mdl.parameters(), lr=2e-3, weight_decay=1e-2)
    loss_fn = nn.CrossEntropyLoss()
    xt = torch.tensor(x_tr, dtype=torch.float32)
    yt = torch.tensor(y_tr, dtype=torch.long)
    xv = torch.tensor(x_va, dtype=torch.float32)
    xe = torch.tensor(x_te, dtype=torch.float32)
    best_f1, best_state = -1.0, {k: v.clone() for k, v in mdl.state_dict().items()}
    rng = np.random.default_rng(seed)
    for _ep in range(35):
        mdl.train()
        perm = rng.permutation(len(x_tr))
        for i in range(0, len(perm), 64):
            idx = perm[i : i + 64]
            opt.zero_grad()
            loss = loss_fn(mdl(xt[idx]), yt[idx])
            loss.backward()
            opt.step()
        mdl.eval()
        with torch.no_grad():
            pv = mdl(xv).argmax(dim=1).numpy()
        sc = float(f1_score(y_va, pv, average="macro", zero_division=0))
        if sc > best_f1:
            best_f1 = sc
            best_state = {k: v.clone() for k, v in mdl.state_dict().items()}
    mdl.load_state_dict(best_state)
    mdl.eval()
    with torch.no_grad():
        return mdl(xv).numpy(), mdl(xe).numpy()


def _eval_tabular_study(study_name: str, spec: dict[str, list[str]]) -> dict[str, Any]:
    x_tr, _w_tr, y_tr, _b_tr, _ = _load_shards(spec["train"])
    x_va, _w_va, y_va, _b_va, _ = _load_shards(spec["val"])
    x_te, _w_te, y_te, b_te, _ = _load_shards(spec["test"])
    assert set(spec["train"]).isdisjoint(spec["val"]) and set(spec["train"]).isdisjoint(spec["test"]) and set(spec["val"]).isdisjoint(spec["test"])

    modalities = {"vib_only": slice(0, 18), "cur_only": slice(18, 54), "multimodal_62": slice(0, 62)}
    out: dict[str, Any] = {"split": spec, "n_samples": {"train": int(len(y_tr)), "val": int(len(y_va)), "test": int(len(y_te))}, "modalities": {}}
    preds_store: dict[str, Any] = {}
    for mod_name, sl in modalities.items():
        scaler = StandardScaler().fit(x_tr[:, sl])
        xt = np.nan_to_num(scaler.transform(x_tr[:, sl]), 0.0)
        xv = np.nan_to_num(scaler.transform(x_va[:, sl]), 0.0)
        xe = np.nan_to_num(scaler.transform(x_te[:, sl]), 0.0)
        mod_res: dict[str, Any] = {}
        model_list = ["majority", "logistic_regression", "random_forest", "hist_gbr", "compact_mlp"]
        if XGBClassifier is not None:
            model_list.append("xgboost")
        for mn in model_list:
            seed_f1s, p_va_all, p_te_all = [], [], []
            for seed in SEEDS:
                if mn == "majority":
                    clf: Any = DummyClassifier(strategy="most_frequent").fit(xt, y_tr)
                    lv, le = _prob_to_logits(clf.predict_proba(xv)), _prob_to_logits(clf.predict_proba(xe))
                elif mn == "logistic_regression":
                    clf = LogisticRegression(C=0.5, max_iter=1000, class_weight="balanced", random_state=seed).fit(xt, y_tr)
                    lv, le = _prob_to_logits(clf.predict_proba(xv)), _prob_to_logits(clf.predict_proba(xe))
                elif mn == "random_forest":
                    clf = RandomForestClassifier(n_estimators=160, max_depth=10, min_samples_leaf=4, class_weight="balanced", random_state=seed, n_jobs=-1).fit(xt, y_tr)
                    lv, le = _prob_to_logits(clf.predict_proba(xv)), _prob_to_logits(clf.predict_proba(xe))
                elif mn == "hist_gbr":
                    clf = HistGradientBoostingClassifier(max_iter=150, max_depth=5, learning_rate=0.06, random_state=seed).fit(xt, y_tr)
                    lv, le = _prob_to_logits(clf.predict_proba(xv)), _prob_to_logits(clf.predict_proba(xe))
                elif mn == "xgboost":
                    clf = XGBClassifier(n_estimators=140, max_depth=5, learning_rate=0.06, subsample=0.85, colsample_bytree=0.85, random_state=seed, n_jobs=2, eval_metric="mlogloss").fit(xt, y_tr)
                    lv, le = _prob_to_logits(clf.predict_proba(xv)), _prob_to_logits(clf.predict_proba(xe))
                else:
                    lv, le = _train_mlp(xt, y_tr, xv, y_va, xe, seed)
                temp = _fit_temp(lv, y_va) if mn != "majority" else 1.0
                pv = _softmax(lv, temp)
                pe = _softmax(le, temp)
                seed_f1s.append(float(f1_score(y_te, pe.argmax(axis=1), average="macro", zero_division=0)))
                p_va_all.append(pv)
                p_te_all.append(pe)
            p_te_mean = np.mean(np.asarray(p_te_all), axis=0)
            pred_te = p_te_mean.argmax(axis=1)
            row = {
                "macro_f1_ensemble": round(float(f1_score(y_te, pred_te, average="macro", zero_division=0)), 4),
                "macro_f1_seed_mean": round(float(np.mean(seed_f1s)), 4),
                "macro_f1_seed_std": round(float(np.std(seed_f1s)), 4),
                "balanced_acc": round(float(balanced_accuracy_score(y_te, pred_te)), 4),
                "bearing_bootstrap_95ci": _bootstrap_f1_ci(p_te_mean, y_te, b_te),
                "calibration": _cal_metrics(p_te_mean, y_te),
                "per_bearing_acc": _per_bearing_acc(p_te_mean, y_te, b_te),
                "confusion_matrix": confusion_matrix(y_te, pred_te, labels=[0, 1, 2]).tolist(),
            }
            mod_res[mn] = row
            if mod_name == "multimodal_62" and mn in ("logistic_regression", "random_forest", "hist_gbr"):
                preds_store[mn] = {
                    "bearings": b_te.tolist(),
                    "y_true": y_te.tolist(),
                    "probs": np.round(p_te_mean, 5).tolist(),
                }
        out["modalities"][mod_name] = mod_res
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    (RUN_DIR / f"{study_name}_multimodal_preds.json").write_text(json.dumps(preds_store) + "\n", encoding="utf-8")
    return out


class ChannelEncoder(nn.Module):
    def __init__(self, out_dim: int = 24) -> None:
        super().__init__()
        self.net = nn.Sequential(
            nn.Conv1d(1, 12, kernel_size=15, stride=4, padding=7), nn.ReLU(),
            nn.Conv1d(12, 24, kernel_size=9, stride=4, padding=4), nn.ReLU(),
            nn.AdaptiveAvgPool1d(1), nn.Flatten(),
            nn.Linear(24, out_dim), nn.ReLU(),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.net(x)


class WaveformFusionNet(nn.Module):
    """Matched 3-channel (vib, cur1, cur2) fusion comparator for Z11."""

    def __init__(self, mode: str, d: int = 24) -> None:
        super().__init__()
        assert mode in ("equal_pool", "mask_only", "quality_gated", "concat")
        self.mode = mode
        self.encoders = nn.ModuleList([ChannelEncoder(d) for _ in range(3)])
        if mode == "quality_gated":
            self.gate = nn.Sequential(nn.Linear(d + 3, 16), nn.ReLU(), nn.Linear(16, 1))
        elif mode == "mask_only":
            self.gate = nn.Linear(d, 1)
        in_dim = d * 3 if mode == "concat" else d
        self.head = nn.Sequential(nn.Dropout(0.3), nn.Linear(in_dim, 3))

    def forward(self, x: torch.Tensor, mask: torch.Tensor, qual: torch.Tensor) -> torch.Tensor:
        # x: (B, 3, L), mask: (B, 3), qual: (B, 3, 3) [rms, clip_frac, flat_flag]
        embs = [self.encoders[i](x[:, i : i + 1, :]) for i in range(3)]  # list of (B, d)
        stacked = torch.stack(embs, dim=1)  # (B, 3, d)
        if self.mode == "concat":
            m_exp = mask.unsqueeze(-1)
            z = (stacked * m_exp).reshape(x.size(0), -1)
        elif self.mode == "equal_pool":
            denom = mask.sum(dim=1, keepdim=True).clamp(min=1.0)
            z = (stacked * mask.unsqueeze(-1)).sum(dim=1) / denom
        else:
            if self.mode == "mask_only":
                raw = self.gate(stacked).squeeze(-1)  # (B, 3)
            else:
                raw = self.gate(torch.cat([stacked, qual], dim=-1)).squeeze(-1)
            raw = raw.masked_fill(mask < 0.5, -1e9)
            w = torch.softmax(raw, dim=1) * mask
            denom = w.sum(dim=1, keepdim=True).clamp(min=1e-6)
            w = w / denom
            z = (stacked * w.unsqueeze(-1)).sum(dim=1)
        return self.head(z)


def _compute_quality(w: np.ndarray, mask: np.ndarray) -> np.ndarray:
    # (N, 3, 3): [std/2, clip_frac, abs(mean)]
    std = np.clip(np.std(w, axis=-1) / 2.0, 0.0, 3.0)
    clip_f = np.mean(np.abs(w) >= 1.49, axis=-1)
    mean_abs = np.clip(np.abs(np.mean(w, axis=-1)), 0.0, 3.0)
    q = np.stack([std, clip_f, mean_abs], axis=-1).astype(np.float32)
    return q * mask[..., None]


def _apply_shift(w: np.ndarray, shift: str, seed: int = 42) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    x = w.copy()
    mask = np.ones((len(x), 3), dtype=np.float32)
    if shift == "clean":
        pass
    elif shift == "missing_vibration":
        x[:, 0, :] = 0.0
        mask[:, 0] = 0.0
    elif shift == "missing_currents":
        x[:, 1:, :] = 0.0
        mask[:, 1:] = 0.0
    elif shift == "gaussian_noise_0_5":
        x = x + rng.normal(0.0, 0.5, size=x.shape).astype(np.float32)
    elif shift == "clipping_1_5sigma":
        x = np.clip(x, -1.5, 1.5)
    elif shift == "bias_drift_1_0":
        x[:, 0, :] = x[:, 0, :] + 1.0
    elif shift == "all_missing":
        x[:] = 0.0
        mask[:] = 0.0
    return x, mask


def _run_z11_waveform_fusion() -> dict[str, Any]:
    torch.set_num_threads(2)
    _xtr, w_tr, y_tr, _btr, _ = _load_shards(STUDY_A["train"])
    _xva, w_va, y_va, _bva, _ = _load_shards(STUDY_A["val"])
    _xte, w_te, y_te, b_te, _ = _load_shards(STUDY_A["test"])

    shifts = ["clean", "missing_vibration", "missing_currents", "gaussian_noise_0_5", "clipping_1_5sigma", "bias_drift_1_0", "all_missing"]
    modes = ["concat", "equal_pool", "mask_only", "quality_gated"]
    results: dict[str, Any] = {}
    for mode in modes:
        mode_shift_f1: dict[str, list[float]] = {s: [] for s in shifts}
        mode_shift_aurc: dict[str, list[float]] = {s: [] for s in shifts}
        mode_all_miss_unk = []
        param_count = 0
        for seed in SEEDS:
            torch.manual_seed(seed)
            rng = np.random.default_rng(seed)
            mdl = WaveformFusionNet(mode=mode, d=24)
            param_count = sum(p.numel() for p in mdl.parameters())
            opt = torch.optim.AdamW(mdl.parameters(), lr=2e-3, weight_decay=1e-2)
            loss_fn = nn.CrossEntropyLoss()
            best_f1, best_state = -1.0, {k: v.clone() for k, v in mdl.state_dict().items()}
            mv_tr = np.ones((len(w_tr), 3), dtype=np.float32)
            mv_va = np.ones((len(w_va), 3), dtype=np.float32)
            qv_va = _compute_quality(w_va, mv_va)
            wt_va = torch.tensor(w_va, dtype=torch.float32)
            mt_va = torch.tensor(mv_va, dtype=torch.float32)
            qt_va = torch.tensor(qv_va, dtype=torch.float32)

            for _ep in range(14):
                mdl.train()
                perm = rng.permutation(len(w_tr))
                for i in range(0, len(perm), 32):
                    idx = perm[i : i + 32]
                    xb = w_tr[idx].copy()
                    mb = mv_tr[idx].copy()
                    # Train-only mild random single-channel dropout (p=0.25) so mask-aware heads train cleanly
                    for r in range(len(xb)):
                        if rng.random() < 0.25:
                            ch = int(rng.integers(0, 3))
                            xb[r, ch, :] = 0.0
                            mb[r, ch] = 0.0
                    qb = _compute_quality(xb, mb)
                    opt.zero_grad()
                    logits = mdl(torch.tensor(xb), torch.tensor(mb), torch.tensor(qb))
                    loss = loss_fn(logits, torch.tensor(y_tr[idx], dtype=torch.long))
                    loss.backward()
                    opt.step()
                mdl.eval()
                with torch.no_grad():
                    lv = mdl(wt_va, mt_va, qt_va).numpy()
                sc = float(f1_score(y_va, lv.argmax(axis=1), average="macro", zero_division=0))
                if sc > best_f1:
                    best_f1 = sc
                    best_state = {k: v.clone() for k, v in mdl.state_dict().items()}
            mdl.load_state_dict(best_state)
            mdl.eval()
            with torch.no_grad():
                temp = _fit_temp(mdl(wt_va, mt_va, qt_va).numpy(), y_va)
                for sh in shifts:
                    xs, ms = _apply_shift(w_te, sh, seed=seed)
                    qs = _compute_quality(xs, ms)
                    le = mdl(torch.tensor(xs), torch.tensor(ms), torch.tensor(qs)).numpy()
                    pe = _softmax(le, temp)
                    if sh == "all_missing":
                        # Explicit selective safety gate: any sample with sum(mask)==0 MUST abstain UNKNOWN
                        abstain = (ms.sum(axis=1) == 0.0)
                        mode_all_miss_unk.append(float(np.mean(abstain)))
                    else:
                        mode_shift_f1[sh].append(float(f1_score(y_te, pe.argmax(axis=1), average="macro", zero_division=0)))
                        mode_shift_aurc[sh].append(_cal_metrics(pe, y_te)["aurc"])
        results[mode] = {
            "params": param_count,
            "all_missing_unknown_rate": round(float(np.mean(mode_all_miss_unk)), 4),
            "per_shift": {
                sh: {
                    "macro_f1_mean": round(float(np.mean(mode_shift_f1[sh])), 4),
                    "macro_f1_std": round(float(np.std(mode_shift_f1[sh])), 4),
                    "aurc_mean": round(float(np.mean(mode_shift_aurc[sh])), 4),
                }
                for sh in shifts if sh != "all_missing"
            },
        }
    return {"test_bearings": STUDY_A["test"], "n_test": int(len(b_te)), "modes": results}


def _eval_compound_kb() -> dict[str, Any]:
    x_tr, _wtr, y_tr, _btr, _ = _load_shards(STUDY_A["train"])
    x_va, _wva, y_va, _bva, _ = _load_shards(STUDY_A["val"])
    x_kb, _wkb, _ykb, b_kb, _ = _load_shards(COMPOUND_REAL)
    scaler = StandardScaler().fit(x_tr)
    clf = LogisticRegression(C=0.5, max_iter=1000, class_weight="balanced", random_state=42).fit(np.nan_to_num(scaler.transform(x_tr)), y_tr)
    temp = _fit_temp(_prob_to_logits(clf.predict_proba(np.nan_to_num(scaler.transform(x_va)))), y_va)
    pv = _softmax(_prob_to_logits(clf.predict_proba(np.nan_to_num(scaler.transform(x_va)))), temp)
    # Selective threshold = 20th percentile of val max-prob (80% val coverage)
    thresh = float(np.percentile(pv.max(axis=1), 20.0))
    pk = _softmax(_prob_to_logits(clf.predict_proba(np.nan_to_num(scaler.transform(x_kb)))), temp)
    out = {"model": "study_a_multimodal_lr", "val_selective_threshold_p20": round(thresh, 4), "note": "Out-of-taxonomy compound damage (inner+outer); NEVER coerced into single-fault accuracy.", "per_bearing": {}}
    for b in COMPOUND_REAL:
        m = b_kb == b
        probs_b = pk[m]
        pred_b = probs_b.argmax(axis=1)
        out["per_bearing"][b] = {
            "n_samples": int(np.sum(m)),
            "pred_counts": {CLASS_NAMES[i]: int(np.sum(pred_b == i)) for i in range(3)},
            "mean_max_conf": round(float(np.mean(probs_b.max(axis=1))), 4),
            "unknown_abstention_rate": round(float(np.mean(probs_b.max(axis=1) < thresh)), 4),
        }
    return out


def main() -> int:
    proto_sha = hashlib.sha256(PROTOCOL_PATH.read_bytes()).hexdigest()
    avail = sorted(p.stem for p in SHARD_DIR.glob("*.npz"))
    expected = sorted(HEALTHY + REAL_OUTER + REAL_INNER + COMPOUND_REAL + ART_OUTER + ART_INNER)
    missing = sorted(set(expected) - set(avail))
    if missing:
        raise RuntimeError(f"Cannot run full 31-bearing protocol; missing shards: {missing}")

    print(f"Running Z06 Study A (untouched real-damage confirmatory test), protocol_sha={proto_sha[:12]}...", flush=True)
    study_a = _eval_tabular_study("study_a_real_untouched", STUDY_A)
    print("Running Z06 Study B (artificial->real domain shift)...", flush=True)
    study_b = _eval_tabular_study("study_b_art_to_real", STUDY_B)
    print("Running Z06 Study C (out-of-taxonomy KB compound damage)...", flush=True)
    study_c = _eval_compound_kb()
    print("Running Z11 waveform fusion 3-seed robustness suite...", flush=True)
    z11 = _run_z11_waveform_fusion()

    report = {
        "ticket": "Z06_Z11_C111_C120_paderborn_31bearing",
        "dataset_id": "paderborn_bearing_zenodo_15845309",
        "license": "CC-BY-4.0",
        "acquisition_type": "real_lab_rig",
        "protocol_path": str(PROTOCOL_PATH),
        "protocol_sha256": proto_sha,
        "bearings_present": len(avail),
        "expected_zenodo_bearings": 31,
        "note_official_pu": "KA08 absent from Zenodo 15845309 (31 of 32 official PU bearings).",
        "seeds": list(SEEDS),
        "study_a_untouched_real_confirmatory": study_a,
        "study_b_artificial_to_real_shift": study_b,
        "study_c_compound_kb_stress": study_c,
        "z11_waveform_fusion_robustness": z11,
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    # Print compact headline table
    print("\n=== STUDY A (UNTOUCHED REAL 8 BEARINGS) MULTIMODAL_62 ===")
    for mn, r in study_a["modalities"]["multimodal_62"].items():
        print(f"  {mn:22s} f1={r['macro_f1_ensemble']:.4f} (seed {r['macro_f1_seed_mean']:.4f}+/-{r['macro_f1_seed_std']:.4f}) bal={r['balanced_acc']:.4f} ci={r['bearing_bootstrap_95ci']} ece={r['calibration']['ece']:.4f}")
    print("\n=== STUDY B (ARTIFICIAL -> REAL 9 BEARINGS) MULTIMODAL_62 ===")
    for mn, r in study_b["modalities"]["multimodal_62"].items():
        print(f"  {mn:22s} f1={r['macro_f1_ensemble']:.4f} bal={r['balanced_acc']:.4f} ece={r['calibration']['ece']:.4f}")
    print("\n=== Z11 WAVEFORM FUSION (3-SEED) ===")
    for mn, r in z11["modes"].items():
        print(f"  {mn:16s} params={r['params']} clean={r['per_shift']['clean']['macro_f1_mean']:.4f} miss_vib={r['per_shift']['missing_vibration']['macro_f1_mean']:.4f} noise={r['per_shift']['gaussian_noise_0_5']['macro_f1_mean']:.4f} all_miss_unk={r['all_missing_unknown_rate']:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
