"""Isolated Z10 foundation-model CPU probe: amazon/chronos-t5-tiny (8M, Apache-2.0, pinned SHA).

Run in an isolated ephemeral uv environment so .venv / requirements.lock stay untouched:
  uv run --python 3.12 --with chronos-forecasting --with torch --with scikit-learn --with numpy \
    python scripts/run_z10_chronos_tiny_probe.py

Evaluates frozen Chronos-T5-tiny encoder embeddings (vibration channel, zero fine-tuning, zero test
leakage) + train-only StandardScaler + balanced LogisticRegression on the EXACT same frozen
Paderborn Study A split (6 train -> 3 val -> 8 untouched real bearings) as Z06!
Honest comparison against classical multimodal LR (0.6243), vib-only LR (0.5594), & majority (0.1818).
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import torch
from chronos import ChronosPipeline
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import balanced_accuracy_score, f1_score
from sklearn.preprocessing import StandardScaler

SHARD_DIR = Path("data/raw/external_vibration_paderborn/shards_31")
OUT_JSON = Path("artifacts/qualification/qual_20261222_z01_z20/experiment_reports/z10_chronos_tiny_paderborn.json")
MODEL_ID = "amazon/chronos-t5-tiny"
REVISION = "66d386d42e09397c547791b86095857f49bcbe29"  # pinned full SHA? Use exact API sha from z10_foundation_feasibility.json

LABEL_MAP = {
    "K001": 0, "K002": 0, "K003": 0, "K004": 0, "K005": 0, "K006": 0,
    "KA04": 1, "KA15": 1, "KA16": 1, "KA22": 1, "KA30": 1,
    "KI04": 2, "KI14": 2, "KI16": 2, "KI17": 2, "KI18": 2, "KI21": 2,
}
STUDY_A = {
    "train": ["K001", "K002", "KA04", "KA15", "KI04", "KI14"],
    "val": ["K004", "KA16", "KI16"],
    "test": ["K003", "K005", "K006", "KA22", "KA30", "KI17", "KI18", "KI21"],
}


def _load_vib(bearings: list[str], context_len: int = 512) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    ws, ys, bs = [], [], []
    for b in bearings:
        with np.load(SHARD_DIR / f"{b}.npz", allow_pickle=False) as z:
            # Vibration channel 0 (2048 @ 4 kHz), take center 512 samples for fast CPU Chronos embed
            w = z["W"][:, 0, :].astype(np.float32)
            start = (w.shape[1] - context_len) // 2
            ws.append(w[:, start : start + context_len])
            ys.append(np.full(w.shape[0], LABEL_MAP[b], dtype=np.int64))
            bs.append(np.asarray([b] * w.shape[0]))
    return np.concatenate(ws), np.concatenate(ys), np.concatenate(bs)


def main() -> int:
    # Load exact verified SHA from z10_foundation_feasibility.json
    meta = json.loads(Path("artifacts/qualification/qual_20261222_z01_z20/experiment_reports/z10_foundation_feasibility.json").read_text(encoding="utf-8"))
    pinned_sha = next(c["sha"] for c in meta["candidates"] if c["repo_id"] == MODEL_ID)
    t0 = time.perf_counter()
    print(f"Loading {MODEL_ID} @ {pinned_sha[:12]} on CPU...", flush=True)
    pipe = ChronosPipeline.from_pretrained(MODEL_ID, revision=pinned_sha, device_map="cpu", dtype=torch.float32)
    load_s = time.perf_counter() - t0

    def embed(arr: np.ndarray, batch_size: int = 32) -> np.ndarray:
        embs = []
        with torch.no_grad():
            for i in range(0, len(arr), batch_size):
                ctx = torch.tensor(arr[i : i + batch_size], dtype=torch.float32)
                e, _scale = pipe.embed(ctx)  # (B, L+1, D)
                embs.append(e.mean(dim=1).cpu().numpy())
        return np.concatenate(embs, axis=0)

    w_tr, y_tr, _ = _load_vib(STUDY_A["train"])
    w_va, y_va, _ = _load_vib(STUDY_A["val"])
    w_te, y_te, b_te = _load_vib(STUDY_A["test"])

    te0 = time.perf_counter()
    e_tr = embed(w_tr)
    e_va = embed(w_va)
    e_te = embed(w_te)
    embed_s = time.perf_counter() - te0

    sc = StandardScaler().fit(e_tr)
    clf = LogisticRegression(C=0.5, max_iter=1000, class_weight="balanced", random_state=42).fit(sc.transform(e_tr), y_tr)
    pred_va = clf.predict(sc.transform(e_va))
    pred_te = clf.predict(sc.transform(e_te))
    per_b = {b: round(float(np.mean(pred_te[b_te == b] == y_te[b_te == b])), 4) for b in STUDY_A["test"]}

    out = {
        "ticket": "Z10_C120_chronos_t5_tiny_probe",
        "model_id": MODEL_ID,
        "revision": pinned_sha,
        "license": "apache-2.0",
        "dataset": "paderborn_31_study_a_untouched_8_real_bearings",
        "modality": "vibration_channel_0_center_512_at_4kHz",
        "embed_dim": int(e_tr.shape[1]),
        "load_time_s": round(load_s, 2),
        "embed_time_s": round(embed_s, 2),
        "val_macro_f1": round(float(f1_score(y_va, pred_va, average="macro", zero_division=0)), 4),
        "test_macro_f1": round(float(f1_score(y_te, pred_te, average="macro", zero_division=0)), 4),
        "test_balanced_acc": round(float(balanced_accuracy_score(y_te, pred_te)), 4),
        "per_bearing_acc": per_b,
        "comparators_same_split": {
            "majority": 0.1818,
            "spectral_vib_only_lr": 0.5594,
            "spectral_multimodal_lr": 0.6243,
            "waveform_fusion_concat_3seed": 0.4284,
        },
        "isolated_env_note": "Executed via uv run --no-project --with chronos-forecasting; keep .venv and requirements.lock untouched.",
    }
    OUT_JSON.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
