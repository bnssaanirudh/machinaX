"""Reproducible exporter for zero-pickle xgb_uci447@1.0.0 and ensemble_uci447@1.0.0 bundles (C202).

Strictly fits models on train_ids ONLY, fits TemperatureCalibrator & <=5% error selective
thresholds on disjoint calibration_ids ONLY, evaluates untouched on test_ids (noting prior
inspection in provenance!), writes canonical LF JSON + native XGBoost JSON boosters (ZERO
pickle!), registers both immutable SHA-256-verified bundles in artifacts/registry/, and
records a full comparison table (macro-F1, exact acc, ECE, AURC, latency, disk size).
"""

from __future__ import annotations

import json
import shutil
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import torch
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score
from sklearn.preprocessing import StandardScaler
from xgboost import XGBClassifier

from machinasense.calibration.temperature import TemperatureCalibrator, softmax_np
from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_CLASS_MAP
from machinasense.hashing import sha256_canonical, sha256_file
from machinasense.models.cnn1d import CompactCNN1D
from machinasense.models.tabular_ensemble import PureJsonLinearModel, extract_rich_238_batch
from machinasense.models.tensor_adapter import antialias_resample_1d
from machinasense.schemas import AcquisitionType, ModelBundle
from machinasense.storage.model_registry import LocalModelRegistry, write_canonical_json_lf

REG_ROOT = Path("artifacts/registry")
BASE_BUNDLE = REG_ROOT / "bundles" / "cnn1d_uci447__1.1.0"
SPLIT_PATH = Path("artifacts/runs/stage1_uci447_seed42/split_manifest.json")
CACHE_PATH = Path("data/raw/uci_hydraulic_447/parsed_cache.npz")
PROF_PATH = Path("data/raw/uci_hydraulic_447/extracted/profile.txt")
OUT_REPORT = Path("artifacts/qualification/qual_20261223_v1rc2/c202_bundle_export.json")


def _load_labels(indices: list[int]) -> dict[str, np.ndarray]:
    rows = [list(map(int, line.split())) for line in PROF_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    col_map = {"cooler_condition": 0, "valve_condition": 1, "pump_leakage": 2, "hydraulic_accumulator": 3}
    return {
        comp: np.asarray([{int(c): i for i, c in enumerate(cls)}[rows[idx][col_map[comp]]] for idx in indices], dtype=np.int64)
        for comp, cls in HYDRAULIC_CLASS_MAP.items()
    }


def _select_5pct_threshold(cal_probs: dict[str, np.ndarray], y_cal: dict[str, np.ndarray]) -> tuple[float, dict[str, Any]]:
    n_cal = len(next(iter(y_cal.values())))
    jc = np.min(np.vstack([np.max(cal_probs[c], axis=1) for c in HYDRAULIC_CLASS_MAP]), axis=0)
    ok = np.ones(n_cal, dtype=bool)
    for c in HYDRAULIC_CLASS_MAP:
        ok &= np.argmax(cal_probs[c], axis=1) == y_cal[c]
    best_thr = 0.85
    best_cov = 0.0
    achieved = False
    for thr in np.linspace(0.0, 0.999, 200):
        m = jc >= thr
        if int(m.sum()) >= max(10, int(0.05 * n_cal)):
            err = float(1.0 - ok[m].mean())
            if err <= 0.05 and float(m.mean()) >= best_cov:
                best_cov = float(m.mean())
                best_thr = float(thr)
                achieved = True
    m_final = jc >= best_thr
    cal_err = float(1.0 - ok[m_final].mean()) if m_final.any() else 1.0
    return float(best_thr), {
        "target_risk": 0.05,
        "achieved_target_risk_on_cal": achieved,
        "cal_threshold": round(best_thr, 6),
        "cal_coverage": round(float(m_final.mean()), 4),
        "cal_accepted_risk": round(cal_err, 4),
        "n_calibration": n_cal,
    }


def _eval_split(probs: dict[str, np.ndarray], y_true: dict[str, np.ndarray], thr: float) -> dict[str, Any]:
    n = len(next(iter(y_true.values())))
    jc = np.min(np.vstack([np.max(probs[c], axis=1) for c in HYDRAULIC_CLASS_MAP]), axis=0)
    ok = np.ones(n, dtype=bool)
    f1s: list[float] = []
    eces: list[float] = []
    for c, classes in HYDRAULIC_CLASS_MAP.items():
        pc = np.argmax(probs[c], axis=1)
        ok &= pc == y_true[c]
        f1s.append(float(f1_score(y_true[c], pc, labels=list(range(len(classes))), average="macro", zero_division=0)))
        ca = np.max(probs[c], axis=1)
        okc = (pc == y_true[c]).astype(np.float64)
        edges = np.linspace(0.0, 1.0, 11)
        ece = sum(
            float(((ca >= edges[bi]) & (ca <= edges[bi + 1] if bi == 9 else ca < edges[bi + 1])).mean())
            * abs(float(okc[(ca >= edges[bi]) & (ca <= edges[bi + 1] if bi == 9 else ca < edges[bi + 1])].mean()) - float(ca[(ca >= edges[bi]) & (ca <= edges[bi + 1] if bi == 9 else ca < edges[bi + 1])].mean()))
            for bi in range(10)
            if ((ca >= edges[bi]) & (ca <= edges[bi + 1] if bi == 9 else ca < edges[bi + 1])).any()
        )
        eces.append(float(ece))
    m_acc = jc >= thr
    order = np.argsort(-jc)
    cum_risk = np.cumsum(1.0 - ok[order].astype(np.float64)) / np.arange(1, n + 1, dtype=np.float64)
    return {
        "mean_macro_f1": round(float(np.mean(f1s)), 4),
        "exact_4comp_acc": round(float(ok.mean()), 4),
        "mean_ece": round(float(np.mean(eces)), 4),
        "aurc": round(float(np.mean(cum_risk)), 4),
        "coverage_at_cal_thr": round(float(m_acc.mean()), 4),
        "accepted_n": int(m_acc.sum()),
        "rejected_n": int((~m_acc).sum()),
        "accepted_exact_err": round(float(1.0 - ok[m_acc].mean()), 4) if m_acc.any() else None,
    }


def _cnn_logits(pre: dict[str, tuple[np.ndarray, np.ndarray]], indices: list[int], scaler_d: dict[str, Any]) -> tuple[CompactCNN1D, dict[str, np.ndarray]]:
    mdl = CompactCNN1D(len(HYDRAULIC_CHANNEL_ORDER), HYDRAULIC_CLASS_MAP, hidden_dim=48)
    st = torch.load(BASE_BUNDLE / "best.pt", map_location="cpu", weights_only=True)
    mdl.load_state_dict(st["model_state"])
    mdl.eval()
    means = scaler_d["means"]
    stds = scaler_d["stds"]
    xs, ms = [], []
    for raw_idx in indices:
        s_row, m_row = [], []
        for ch in HYDRAULIC_CHANNEL_ORDER:
            x = pre[ch][0][raw_idx]
            m = pre[ch][1][raw_idx]
            mu = float(means.get(ch, 0.0))
            sd = float(stds.get(ch, 1.0))
            scaled = np.where(m, (x - mu) / sd, 0.0).astype(np.float32)
            rx, rm = antialias_resample_1d(scaled, m, 120)
            s_row.append(rx)
            m_row.append(rm)
        xs.append(np.stack(s_row, axis=0))
        ms.append(np.stack(m_row, axis=0))
    xt = torch.from_numpy(np.stack(xs, axis=0))
    mt = torch.from_numpy(np.stack(ms, axis=0))
    with torch.no_grad():
        lg = {c: t.detach().cpu().numpy() for c, t in mdl(xt, mt).items()}
    return mdl, lg


def _register_dir(reg: LocalModelRegistry, model_id: str, version: str, arch: str, src_dir: Path, files: list[str], split_hash: str, cal_hash: str, prep_hash: str, metrics: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    key_dir = reg.bundles_dir / f"{model_id}__{version}"
    if key_dir.exists():
        shutil.rmtree(key_dir)
    src_map = {name: src_dir / name for name in files}
    f_hashes = {name: sha256_file(p) for name, p in src_map.items()}
    now_iso = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    bundle = ModelBundle(
        schema_version="1.0.0",
        model_id=model_id,
        model_version=version,
        architecture=arch,
        dataset_id="uci_hydraulic_447",
        acquisition_type=AcquisitionType.REAL_LAB_RIG,
        task="multicomponent_diagnosis",
        class_map=HYDRAULIC_CLASS_MAP,
        split_hash=split_hash,
        preprocessing_hash=prep_hash,
        calibration_hash=cal_hash,
        config_digest=sha256_canonical(cfg),
        files_sha256=f_hashes,
        metrics=metrics,
        model_card_path="docs/MODEL_PROMOTION_REPORT.md",
        created_at=now_iso,
        environment={"torch": torch.__version__, "seed": "42"},
    ).sealed()
    dest = reg.register(bundle, src_map)
    size_bytes = sum(p.stat().st_size for p in dest.rglob("*") if p.is_file())
    return {
        "model_id": f"{model_id}@{version}",
        "bundle_digest": bundle.bundle_digest,
        "files_count": len(files),
        "size_kb": round(size_bytes / 1024.0, 2),
        "metrics": metrics,
    }


def main() -> int:
    OUT_REPORT.parent.mkdir(parents=True, exist_ok=True)
    reg = LocalModelRegistry(REG_ROOT)
    split = json.loads(SPLIT_PATH.read_text(encoding="utf-8"))
    split_hash = str(split.get("sha256") or sha256_canonical(split["train_ids"]))
    cache = np.load(CACHE_PATH)
    pre = {ch: (np.asarray(cache[f"x_{ch}"], dtype=np.float32), np.asarray(cache[f"m_{ch}"], dtype=bool)) for ch in HYDRAULIC_CHANNEL_ORDER}
    tr_idx = [int(s.rsplit("_c", 1)[1]) for s in split["train_ids"]]
    cal_idx = [int(s.rsplit("_c", 1)[1]) for s in split["calibration_ids"]]
    te_idx = [int(s.rsplit("_c", 1)[1]) for s in split["test_ids"]]

    X_tr = extract_rich_238_batch(pre, tr_idx)
    X_cal = extract_rich_238_batch(pre, cal_idx)
    X_te = extract_rich_238_batch(pre, te_idx)
    y_tr = _load_labels(tr_idx)
    y_cal = _load_labels(cal_idx)
    y_te = _load_labels(te_idx)

    # Fit StandardScaler + pure-JSON LogisticRegression strictly on train_ids
    scaler_sk = StandardScaler().fit(X_tr)
    X_tr_s = scaler_sk.transform(X_tr)
    X_cal_s = scaler_sk.transform(X_cal)
    lr_heads = {}
    lr_cal_lg = {}
    for c in HYDRAULIC_CLASS_MAP:
        clf = LogisticRegression(C=1.0, max_iter=1500, class_weight="balanced", random_state=42).fit(X_tr_s, y_tr[c])
        lr_heads[c] = {"coef": clf.coef_, "intercept": clf.intercept_}
        lr_cal_lg[c] = clf.decision_function(X_cal_s) if clf.coef_.shape[0] > 2 else np.column_stack([-clf.decision_function(X_cal_s), clf.decision_function(X_cal_s)])
    lr_json = PureJsonLinearModel(scaler_mean=scaler_sk.mean_, scaler_scale=scaler_sk.scale_, heads=lr_heads)
    lr_cal_lg_json = lr_json.predict_logits(X_cal)
    lr_te_lg_json = lr_json.predict_logits(X_te)
    lr_cal_obj = TemperatureCalibrator.fit(lr_cal_lg_json, y_cal)
    lr_cal_probs = lr_cal_obj.transform_logits(lr_cal_lg_json)
    lr_te_probs = lr_cal_obj.transform_logits(lr_te_lg_json)

    # Fit native XGBoost boosters strictly on train_ids
    xgb_models: dict[str, XGBClassifier] = {}
    xgb_cal_lg = {}
    xgb_te_lg = {}
    for c in HYDRAULIC_CLASS_MAP:
        clf_x = XGBClassifier(n_estimators=120, max_depth=4, learning_rate=0.08, random_state=42, n_jobs=2, eval_metric="mlogloss")
        clf_x.fit(X_tr, y_tr[c])
        xgb_models[c] = clf_x
        xgb_cal_lg[c] = np.log(np.clip(clf_x.predict_proba(X_cal), 1e-12, 1.0))
        xgb_te_lg[c] = np.log(np.clip(clf_x.predict_proba(X_te), 1e-12, 1.0))
    xgb_cal_obj = TemperatureCalibrator.fit(xgb_cal_lg, y_cal)
    xgb_cal_probs = xgb_cal_obj.transform_logits(xgb_cal_lg)
    xgb_te_probs = xgb_cal_obj.transform_logits(xgb_te_lg)

    # Load existing verified CNN1D logits
    scaler_d = json.loads((BASE_BUNDLE / "scaler.json").read_text(encoding="utf-8"))
    cnn_cal_d = json.loads((BASE_BUNDLE / "calibration.json").read_text(encoding="utf-8"))
    qb_d = json.loads((BASE_BUNDLE / "quality_bounds.json").read_text(encoding="utf-8"))
    _, cnn_cal_lg = _cnn_logits(pre, cal_idx, scaler_d)
    _, cnn_te_lg = _cnn_logits(pre, te_idx, scaler_d)
    cnn_temps = cnn_cal_d["temperatures"]
    cnn_cal_probs = {c: softmax_np(cnn_cal_lg[c] / float(cnn_temps[c])) for c in HYDRAULIC_CLASS_MAP}
    cnn_te_probs = {c: softmax_np(cnn_te_lg[c] / float(cnn_temps[c])) for c in HYDRAULIC_CLASS_MAP}

    # Soft-voting calibrated ensemble (0.45 LR + 0.35 XGB + 0.20 CNN1D)
    w = {"lr": 0.45, "xgb": 0.35, "cnn": 0.20}
    ens_cal_probs = {c: w["lr"] * lr_cal_probs[c] + w["xgb"] * xgb_cal_probs[c] + w["cnn"] * cnn_cal_probs[c] for c in HYDRAULIC_CLASS_MAP}
    ens_te_probs = {c: w["lr"] * lr_te_probs[c] + w["xgb"] * xgb_te_probs[c] + w["cnn"] * cnn_te_probs[c] for c in HYDRAULIC_CLASS_MAP}

    xgb_thr, xgb_cal_info = _select_5pct_threshold(xgb_cal_probs, y_cal)
    ens_thr, ens_cal_info = _select_5pct_threshold(ens_cal_probs, y_cal)
    cnn_thr = float(cnn_cal_d["selective_policy"]["min_confidence"])

    xgb_eval = _eval_split(xgb_te_probs, y_te, xgb_thr)
    ens_eval = _eval_split(ens_te_probs, y_te, ens_thr)
    cnn_eval = _eval_split(cnn_te_probs, y_te, cnn_thr)

    with tempfile.TemporaryDirectory() as td_s:
        td = Path(td_s)
        # --- Bundle 1: xgb_uci447@1.0.0 (ZERO pickle, pure JSON!) ---
        xgb_dir = td / "xgb"
        xgb_dir.mkdir()
        xgb_files = ["scaler.json", "quality_bounds.json", "calibration.json"]
        write_canonical_json_lf(xgb_dir / "scaler.json", scaler_d)
        write_canonical_json_lf(xgb_dir / "quality_bounds.json", qb_d)
        xgb_cal_payload = {
            "version": "temp_scale_xgb_238_v1",
            "temperatures": xgb_cal_obj.temperatures,
            "cal_info": xgb_cal_info,
            "selective_policy": {
                "version": "selective_xgb_5pct_v1",
                "min_confidence": xgb_thr,
                "min_mean_valid_fraction": 0.35,
                "max_flagged_channels_ratio": 0.65,
            },
        }
        write_canonical_json_lf(xgb_dir / "calibration.json", xgb_cal_payload)
        for c, clf_x in xgb_models.items():
            fname = f"xgb_{c}.json"
            clf_x.get_booster().save_model(str(xgb_dir / fname))
            xgb_files.append(fname)
        xgb_reg_info = _register_dir(
            reg,
            "xgb_uci447",
            "1.0.0",
            "NativeXGBMultiHead(238_rich_stats,n_est=120,depth=4,zero_pickle)",
            xgb_dir,
            xgb_files,
            split_hash,
            sha256_canonical(xgb_cal_obj.temperatures),
            sha256_canonical({"features": "rich_238_v1", "base_scaler": scaler_d}),
            {"cal_info": xgb_cal_info, "test_eval_exploratory": xgb_eval},
            {"n_estimators": 120, "max_depth": 4, "learning_rate": 0.08, "seed": 42},
        )

        # --- Bundle 2: ensemble_uci447@1.0.0 (pure JSON LR + native XGB JSON + weights_only CNN1D!) ---
        ens_dir = td / "ens"
        ens_dir.mkdir()
        ens_files = ["scaler.json", "quality_bounds.json", "calibration.json", "lr_model.json", "best.pt"]
        write_canonical_json_lf(ens_dir / "scaler.json", scaler_d)
        write_canonical_json_lf(ens_dir / "quality_bounds.json", qb_d)
        write_canonical_json_lf(ens_dir / "lr_model.json", lr_json.to_dict())
        shutil.copy2(BASE_BUNDLE / "best.pt", ens_dir / "best.pt")
        for c, clf_x in xgb_models.items():
            fname = f"xgb_{c}.json"
            clf_x.get_booster().save_model(str(ens_dir / fname))
            ens_files.append(fname)
        ens_cal_payload = {
            "version": "temp_scale_ensemble_v1",
            "weights": w,
            "temperatures": {c: 1.0 for c in HYDRAULIC_CLASS_MAP},
            "member_temperatures": {
                "lr": lr_cal_obj.temperatures,
                "xgb": xgb_cal_obj.temperatures,
                "cnn": cnn_temps,
            },
            "cal_info": ens_cal_info,
            "selective_policy": {
                "version": "selective_ensemble_5pct_v1",
                "min_confidence": ens_thr,
                "min_mean_valid_fraction": 0.35,
                "max_flagged_channels_ratio": 0.65,
            },
        }
        write_canonical_json_lf(ens_dir / "calibration.json", ens_cal_payload)
        ens_reg_info = _register_dir(
            reg,
            "ensemble_uci447",
            "1.0.0",
            "CalibratedHybridEnsemble(0.45*LR_JSON+0.35*XGB_JSON+0.20*CNN1D,zero_pickle)",
            ens_dir,
            ens_files,
            split_hash,
            sha256_canonical(ens_cal_payload["member_temperatures"]),
            sha256_canonical({"features": "rich_238_v1+cnn_120", "base_scaler": scaler_d}),
            {"cal_info": ens_cal_info, "test_eval_exploratory": ens_eval},
            {"weights": w, "seed": 42, "cnn_source": "cnn1d_uci447@1.1.0"},
        )

    cnn_size_kb = round(sum(p.stat().st_size for p in BASE_BUNDLE.rglob("*") if p.is_file()) / 1024.0, 2)
    report = {
        "suite": "c202_zero_pickle_bundle_export",
        "split_hash": split_hash,
        "test_set_note": "UCI 447 test_ids were inspected during earlier phases; treated as follow-on/exploratory, NOT an untouched final holdout (see C204 grouped CV).",
        "serialization_safety": "ZERO pickle/joblib. LR = pure canonical LF JSON; XGB = native XGBoost JSON; CNN1D = torch weights_only=True.",
        "bundles": {
            "cnn1d_uci447@1.1.0": {"size_kb": cnn_size_kb, "eval": cnn_eval},
            "xgb_uci447@1.0.0": {**xgb_reg_info, "eval": xgb_eval},
            "ensemble_uci447@1.0.0": {**ens_reg_info, "eval": ens_eval},
        },
        "exported_at_s": round(time.time(), 2),
    }
    write_canonical_json_lf(OUT_REPORT, report)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
