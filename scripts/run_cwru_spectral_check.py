"""Check whether FFT/spectral features generalize better across unseen CWRU fault diameters (0.007->0.014in)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from scipy.io import loadmat
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import balanced_accuracy_score, f1_score
from sklearn.preprocessing import StandardScaler

from machinasense.data.cwru import CWRU_CLASSES, CWRU_FILE_TABLE, download_cwru_subset


def _spectral_features(seg: np.ndarray, n_bands: int = 16) -> np.ndarray:
    """Domain-invariant time + log-FFT band-energy features (normalized per window to resist amplitude shift!)."""
    x = seg.astype(np.float64)
    x_c = x - np.mean(x)
    rms = float(np.sqrt(np.mean(x_c * x_c)) + 1e-12)
    x_n = x_c / rms  # amplitude-normalized so fault-diameter amplitude growth doesn't break shift!
    kurt = float(np.mean(x_n**4))
    skew = float(np.mean(x_n**3))
    crest = float(np.max(np.abs(x_n)))
    spec = np.abs(np.fft.rfft(x_n * np.hanning(len(x_n))))
    spec = spec / (np.sum(spec) + 1e-12)
    edges = np.linspace(0, len(spec), n_bands + 1, dtype=int)
    bands = [float(np.sum(spec[edges[i] : max(edges[i] + 1, edges[i + 1])])) for i in range(n_bands)]
    # Envelope spectrum (Hilbert-lite via rectified signal FFT)
    env = np.abs(x_n) - np.mean(np.abs(x_n))
    env_sp = np.abs(np.fft.rfft(env))
    env_sp = env_sp / (np.sum(env_sp) + 1e-12)
    env_edges = np.linspace(0, len(env_sp) // 4, 8 + 1, dtype=int)
    env_bands = [float(np.sum(env_sp[env_edges[i] : max(env_edges[i] + 1, env_edges[i + 1])])) for i in range(8)]
    return np.asarray([kurt, skew, crest, *bands, *env_bands], dtype=np.float32)


def main() -> int:
    files_dir, _ = download_cwru_subset(Path("data/raw"))
    tr_f, tr_y, te_f, te_y = [], [], [], []
    for fid, label, diam, load_hp, _rpm in CWRU_FILE_TABLE:
        mat = loadmat(str(files_dir / f"{fid}.mat"))
        de_k = next(k for k in mat if k.endswith("_DE_time"))
        sig = np.asarray(mat[de_k], dtype=np.float32).reshape(-1)
        n_win = min(80, len(sig) // 1024)
        is_train = (diam == 0.007) or (diam == 0.0 and load_hp in {0, 1})
        is_test = (diam == 0.014) or (diam == 0.0 and load_hp in {2, 3})
        cls_i = CWRU_CLASSES.index(label)
        for w_i in range(n_win):
            seg = sig[w_i * 1024 : (w_i + 1) * 1024]
            fv = _spectral_features(seg)
            if is_train:
                tr_f.append(fv)
                tr_y.append(cls_i)
            elif is_test:
                te_f.append(fv)
                te_y.append(cls_i)

    X_tr = np.asarray(tr_f, np.float32)
    y_tr = np.asarray(tr_y, np.int64)
    X_te = np.asarray(te_f, np.float32)
    y_te = np.asarray(te_y, np.int64)
    sc = StandardScaler().fit(X_tr)
    X_tr_s, X_te_s = sc.transform(X_tr), sc.transform(X_te)

    results = {}
    for name, mdl in (
        ("spectral_logistic", LogisticRegression(max_iter=1000, class_weight="balanced", random_state=42)),
        ("spectral_rf", RandomForestClassifier(n_estimators=200, class_weight="balanced_subsample", random_state=42, n_jobs=1)),
    ):
        mdl.fit(X_tr_s, y_tr)
        pred = mdl.predict(X_te_s)
        results[name] = {
            "macro_f1": float(f1_score(y_te, pred, average="macro", zero_division=0)),
            "balanced_acc": float(balanced_accuracy_score(y_te, pred)),
        }

    out = {
        "stage": "cwru_severity_disjoint_spectral_comparison",
        "raw_cnn_baseline_macro_f1_mean": 0.4390,
        "features": "per-window RMS-normalized kurtosis/skew/crest + 16 normalized FFT bands + 8 low-freq rectified-envelope bands",
        "models": results,
    }
    out_p = Path("artifacts/runs/stage7_cwru_transfer/cwru_severity_spectral.json")
    out_p.write_text(json.dumps(out, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
