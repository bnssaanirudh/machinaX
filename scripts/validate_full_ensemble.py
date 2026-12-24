"""Rebuild the three-model architecture independently per guarded UCI 447 fold."""

import argparse
import json
from pathlib import Path

import numpy as np
import torch
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits
from xgboost import XGBClassifier

from machinasense.calibration.temperature import TemperatureCalibrator
from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_CLASS_MAP
from machinasense.models.cnn1d import CompactCNN1D
from machinasense.models.tensor_adapter import antialias_resample_1d
from run_c204_grouped_cv import _eval_probs, extract_rich_238_batch


def guarded(pool, held):
    return pool[~np.isin(pool, (held[:, None] + np.arange(-5, 6)).ravel())]


def threshold(p, y):
    confidence = np.min([a.max(1) for a in p.values()], axis=0)
    correct = np.all([p[c].argmax(1) == y[c] for c in y], axis=0)
    for t in np.unique(confidence):
        mask = confidence >= t
        if mask.sum() >= max(10, len(mask) * 0.05) and (~correct[mask]).mean() <= 0.05:
            return float(t)
    return 1.01


def run(root, out):
    torch.set_num_threads(2)
    cache = np.load(root / "parsed_cache.npz")
    raw = {
        c: (cache["x_" + c].astype("f"), cache["m_" + c].astype(bool))
        for c in HYDRAULIC_CHANNEL_ORDER
    }
    profile = np.loadtxt(root / "extracted/profile.txt", dtype=int)
    names = ["cooler_condition", "valve_condition", "pump_leakage", "hydraulic_accumulator"]
    y = {
        c: np.array([list(map(int, classes)).index(v) for v in profile[:, names.index(c)]])
        for c, classes in HYDRAULIC_CLASS_MAP.items()
    }
    n = len(profile)
    features = extract_rich_238_batch(raw, list(range(n)))
    signals, masks = [], []
    for a, m in raw.values():
        pairs = [antialias_resample_1d(x, mask, 120) for x, mask in zip(a, m, strict=True)]
        signals.append(np.stack([v[0] for v in pairs]))
        masks.append(np.stack([v[1] for v in pairs]))
    x = np.stack(signals, axis=1)
    valid = np.stack(masks, axis=1).astype(bool)
    mask = torch.from_numpy(valid)
    groups = np.arange(n) // 40
    folds = []
    for k, (pool, ev) in enumerate(
        StratifiedGroupKFold(5).split(features, y[names[0]] * 10 + y[names[2]], groups)
    ):
        pool = guarded(pool, ev)
        is_cal = np.isin(groups[pool], np.unique(groups[pool])[::5])
        cal = pool[is_cal]
        tr = guarded(pool[~is_cal], cal)
        torch.manual_seed(42 + k)
        print(k, len(tr), len(cal), len(ev), flush=True)
        mean = np.mean(x[tr], where=valid[tr], axis=(0, 2), keepdims=True)
        std = np.std(x[tr], where=valid[tr], axis=(0, 2), keepdims=True)
        xt = torch.tensor(
            np.where(valid, (x - mean) / np.maximum(std, 1e-6), 0), dtype=torch.float32
        )
        model = CompactCNN1D(len(raw), HYDRAULIC_CLASS_MAP, hidden_dim=48)
        opt = torch.optim.AdamW(model.parameters(), lr=0.002)
        labels = {c: torch.tensor(a, dtype=torch.long) for c, a in y.items()}
        for _ in range(12):
            for ix in torch.randperm(len(tr)).split(64):
                idx = tr[ix.numpy()]
                pred = model(xt[idx], mask[idx])
                loss = sum(torch.nn.functional.cross_entropy(pred[c], labels[c][idx]) for c in y)
                opt.zero_grad()
                loss.backward()
                opt.step()
        model.eval()
        both = np.r_[cal, ev]
        with torch.no_grad():
            cnn = {c: a.numpy() for c, a in model(xt[both], mask[both]).items()}
        scaled = StandardScaler().fit(features[tr]).transform(features)
        lr, xgb = {}, {}
        for c in y:
            for target, clf, matrix in [
                (
                    lr,
                    LogisticRegression(max_iter=1500, class_weight="balanced", random_state=42),
                    scaled,
                ),
                (
                    xgb,
                    XGBClassifier(
                        n_estimators=120,
                        max_depth=4,
                        learning_rate=0.08,
                        random_state=42,
                        n_jobs=2,
                        eval_metric="mlogloss",
                    ),
                    features,
                ),
            ]:
                classes, encoded = np.unique(y[c][tr], return_inverse=True)
                probs = np.full((len(both), len(HYDRAULIC_CLASS_MAP[c])), 1e-12)
                probs[:, classes] = clf.fit(matrix[tr], encoded).predict_proba(matrix[both])
                target[c] = np.log(np.clip(probs, 1e-12, 1))
        yc = {c: a[cal] for c, a in y.items()}
        mix = {c: np.zeros_like(a, dtype=float) for c, a in cnn.items()}
        for weight, lg in [(0.45, lr), (0.35, xgb), (0.20, cnn)]:
            temps = TemperatureCalibrator.fit({c: a[: len(cal)] for c, a in lg.items()}, yc)
            for c, p in temps.transform_logits(lg).items():
                mix[c] += weight * p
        t = threshold({c: a[: len(cal)] for c, a in mix.items()}, yc)
        res = _eval_probs(
            {c: a[len(cal) :] for c, a in mix.items()}, {c: a[ev] for c, a in y.items()}, t
        )
        # Exploratory only: a fixed confidence floor, reported alongside the original policy.
        conservative = _eval_probs(
            {c: a[len(cal) :] for c, a in mix.items()},
            {c: a[ev] for c, a in y.items()},
            max(0.8, t),
        )
        res["exploratory_floor_080"] = conservative
        # Exploratory comparison on previously inspected folds. Never promote from here.
        held = {c: a[len(cal) :] for c, a in mix.items()}
        quality = np.min([v.max(1) for v in held.values()], axis=0)
        correct = np.all([held[c].argmax(1) == y[c][ev] for c in held], axis=0)
        agree = np.all(
            [lr[c][len(cal) :].argmax(1) == xgb[c][len(cal) :].argmax(1) for c in held], axis=0
        )
        policies = {
            "floor_070": quality >= max(t, 0.70),
            "lr_xgb_agreement": (quality >= t) & agree,
            "floor_070_agreement": (quality >= max(t, 0.70)) & agree,
        }
        res["exploratory"] = {}
        for label, accepted_mask in policies.items():
            count = int(accepted_mask.sum())
            wrong_count = int((accepted_mask & ~correct).sum())
            res["exploratory"][label] = dict(
                accepted=count,
                errors=wrong_count,
                coverage=count / len(ev),
                risk=wrong_count / count if count else None,
            )
        folds.append(
            dict(
                fold=k, train=len(tr), calibration=len(cal), evaluation=len(ev), threshold=t, **res
            )
        )
        print(folds[-1], flush=True)
    accepted = sum(f["acc_n"] for f in folds)
    errors = sum(round(f["acc_n"] * (f["err_at_cal5"] or 0)) for f in folds)
    candidates = [f["exploratory_floor_080"] for f in folds]
    kept = sum(v["acc_n"] for v in candidates)
    wrong = sum(round(v["acc_n"] * (v["err_at_cal5"] or 0)) for v in candidates)
    comparison = {}
    for label in folds[0]["exploratory"]:
        stats = [f["exploratory"][label] for f in folds]
        total = sum(f["accepted"] for f in stats)
        misses = sum(f["errors"] for f in stats)
        comparison[label] = dict(
            accepted=total,
            errors=misses,
            coverage=total / n,
            risk=misses / total if total else None,
            minimum_fold_coverage=min(f["coverage"] for f in stats),
            worst_fold_risk=max((f["risk"] for f in stats if f["risk"] is not None), default=None),
        )
    report = dict(
        exploratory=comparison,
        exploratory_floor_080=dict(
            accepted=kept, errors=wrong, coverage=kept / n, risk=wrong / kept if kept else None
        ),
        dataset="UCI 447",
        cycles=n,
        folds=folds,
        coverage=accepted / n,
        accepted=accepted,
        errors=errors,
        risk=errors / accepted if accepted else None,
        cnn_epochs=12,
        guard=5,
        block=40,
    )
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    with threadpool_limits(limits=2):
        run(args.root, args.out)
