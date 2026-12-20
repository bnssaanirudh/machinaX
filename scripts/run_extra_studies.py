"""High-value remaining scientific & systems verification suite.

Subcommands:
- ``cmapss_advanced``: C-MAPSS GRU RUL comparator on FD001 + locally-weighted (scaled) conformal intervals across FD001-FD004
- ``cwru_severity``: CWRU unseen-fault-diameter generalization (0.007" train -> 0.014" test)
- ``stream_bench``: 1,000-cycle sustained local host streaming benchmark (ring buffer -> FastAPI -> WAL SQLite -> RSS & integrity audit)
- ``export_bundle``: Package real trained cnn1d_seed42 + scaler + v1.1 TemperatureCalibrator + QualityMonitor + SelectivePolicy into LocalModelRegistry
- ``v13_fusion``: Protocol v1.3 balanced fusion (aug_prob=0.30, epochs=24, 3 seeds 17/42/88)
"""

from __future__ import annotations

import argparse
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import psutil
import torch
import torch.nn as nn
from fastapi.testclient import TestClient
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import balanced_accuracy_score, f1_score
from sklearn.preprocessing import StandardScaler

from machinasense.calibration.selective import SelectivePolicy
from machinasense.calibration.temperature import TemperatureCalibrator, softmax_np
from machinasense.data.cmapss import (
    CMAPSS_COLUMNS,
    build_causal_windows,
    calibrate_engine_conformal,
    parse_cmapss_train,
    phm08_asymmetric_score,
    split_engines,
)
from machinasense.data.cwru import CWRU_CLASSES, CWRU_FILE_TABLE, download_cwru_subset
from machinasense.data.hydraulic_cache import load_hydraulic_cached
from machinasense.data.hydraulic_spec import (
    HYDRAULIC_CHANNEL_ORDER,
    HYDRAULIC_CHANNELS,
    HYDRAULIC_CLASS_MAP,
    HYDRAULIC_COMPONENTS,
)
from machinasense.data.splits import load_split_manifest
from machinasense.evaluation.metrics import evaluate_multicomponent
from machinasense.features.preprocess import ChannelScaler
from machinasense.features.quality import QualityMonitor
from machinasense.hashing import sha256_canonical, sha256_file
from machinasense.models.cnn1d import CompactCNN1D
from machinasense.models.fusion import FusionDiagnosticModel
from machinasense.models.losses import (
    IGNORE_LABEL_INDEX,
    MaskedMultiTaskLoss,
    compute_train_class_weights,
    encode_targets,
)
from machinasense.models.stage3_runner import _eval_split_selective, _stacked
from machinasense.models.stage6_benchmark import MATRIX_CORRUPTIONS
from machinasense.models.stage6_v12_aug import _augment_batch_with_live_quality
from machinasense.models.tensor_adapter import build_multirate_tensors
from machinasense.models.trainer import seed_everything
from machinasense.replay.gateway import AssetStreamBuffer, TelemetryEvent
from machinasense.robustness.corruptions import apply_corruption
from machinasense.schemas import AcquisitionType, ModelBundle
from machinasense.serving.api import LoadedModelState, create_app
from machinasense.storage.model_registry import LocalModelRegistry
from machinasense.storage.sqlite_audit import SQLiteAuditStore


def run_cmapss_advanced() -> dict[str, Any]:
    """Compare unscaled vs locally-weighted conformal intervals (FD001-FD004) + causal GRU RUL on FD001."""
    data_dir = Path("data/raw/nasa_cmapss/extracted")
    feat_cols = ["op_setting_1", "op_setting_2", "op_setting_3"] + [f"sensor_{i}" for i in range(1, 22)]
    out_subs: dict[str, Any] = {}

    for subset in ("FD001", "FD002", "FD003", "FD004"):
        df_tr = parse_cmapss_train(data_dir / f"train_{subset}.txt")
        df_te = pd.read_csv(data_dir / f"test_{subset}.txt", sep=r"\s+", header=None).iloc[:, :26].copy()
        df_te.columns = CMAPSS_COLUMNS
        df_te["engine_id"] = df_te["engine_id"].astype(int)
        df_te["cycle"] = df_te["cycle"].astype(int)
        rul_gt = pd.read_csv(data_dir / f"RUL_{subset}.txt", sep=r"\s+", header=None).iloc[:, 0].to_numpy(np.float32)
        max_te = df_te.groupby("engine_id")["cycle"].transform("max")
        rmap = {eid: float(rul_gt[i]) for i, eid in enumerate(sorted(df_te["engine_id"].unique()))}
        df_te["rul"] = (df_te["engine_id"].map(rmap) + (max_te - df_te["cycle"])).astype(np.float32)

        sp = split_engines(df_tr["engine_id"].tolist(), seed=42)
        fit_e = sorted(sp["train"] + sp["validation"])
        cal_e = sorted(sp["calibration"] + sp["test"])
        sc = StandardScaler().fit(df_tr[df_tr["engine_id"].isin(fit_e)][feat_cols].to_numpy(np.float32))
        df_tr_s = df_tr.copy()
        df_tr_s[feat_cols] = sc.transform(df_tr[feat_cols].to_numpy(np.float32))
        df_te_s = df_te.copy()
        df_te_s[feat_cols] = sc.transform(df_te[feat_cols].to_numpy(np.float32))

        X_tr, y_tr_raw, _, _ = build_causal_windows(df_tr_s[df_tr_s["engine_id"].isin(fit_e)], feat_cols, window=20)
        X_ca, y_ca, e_ca, _ = build_causal_windows(df_tr_s[df_tr_s["engine_id"].isin(cal_e)], feat_cols, window=20)
        X_te, y_te, e_te, c_te = build_causal_windows(df_te_s, feat_cols, window=20)

        # Fit HistGBR on capped train target (125)
        hg = HistGradientBoostingRegressor(max_depth=5, max_iter=100, random_state=42)
        hg.fit(X_tr, np.minimum(y_tr_raw, 125.0))
        p_ca = np.maximum(0.0, hg.predict(X_ca))
        p_te = np.maximum(0.0, hg.predict(X_te))
        last_df = pd.DataFrame({"e": e_te, "c": c_te, "yt": y_te, "yp": p_te}).sort_values("c").groupby("e", as_index=False).last()
        u_yt = last_df["yt"].to_numpy(np.float64)
        u_yp = last_df["yp"].to_numpy(np.float64)

        # Method A: unscaled random_truncation (v2 baseline)
        iv_raw = calibrate_engine_conformal(y_ca, p_ca, e_ca, alpha=0.1, mode="random_truncation", seed=42)
        cov_raw = float(np.mean(np.abs(u_yp - u_yt) <= iv_raw.half_width))
        w_raw = float(2.0 * iv_raw.half_width)

        # Method B: locally-weighted normalized conformal: |y - yhat| / (1 + yhat / 40) on capped cal regime (<=145)
        df_ca = pd.DataFrame({"e": e_ca, "yt": y_ca, "yp": p_ca})
        df_ca_mid = df_ca[df_ca["yt"] <= 145.0]
        rng = np.random.default_rng(42)
        scores_norm = []
        for _, grp in df_ca_mid.groupby("e", sort=True):
            errs = np.abs(grp["yt"].to_numpy(np.float64) - grp["yp"].to_numpy(np.float64))
            scales = 1.0 + grp["yp"].to_numpy(np.float64) / 40.0
            i_pick = int(rng.integers(0, len(errs)))
            scores_norm.append(float(errs[i_pick] / scales[i_pick]))
        sn = np.sort(np.asarray(scores_norm, dtype=np.float64))
        k = min(len(sn), max(1, int(np.ceil((len(sn) + 1) * 0.9))))
        q_norm = float(sn[k - 1])
        half_w_te = q_norm * (1.0 + u_yp / 40.0)
        cov_norm = float(np.mean(np.abs(u_yp - u_yt) <= half_w_te))
        w_norm = float(np.mean(2.0 * half_w_te))

        entry: dict[str, Any] = {
            "n_test_engines": int(len(u_yt)),
            "hgbr_rmse": float(np.sqrt(np.mean((u_yp - u_yt) ** 2))),
            "unscaled_random_truncation": {"coverage": cov_raw, "mean_width": w_raw},
            "scaled_capped145_conformal": {
                "coverage": cov_norm,
                "mean_width": w_norm,
                "assumption": "Assumes test truncation RUL <= 145; adaptive width scales with (1 + yhat/40).",
            },
        }

        # Optional PyTorch causal GRU sequence comparator on FD001 (strictly 20-cycle engine windows!)
        if subset == "FD001":
            seed_everything(42)

            def _seq_windows(frame: pd.DataFrame, seq_len: int = 20):
                seqs, ys, es, cs = [], [], [], []
                for eid, grp in frame.groupby("engine_id", sort=True):
                    g = grp.sort_values("cycle")
                    vals = g[feat_cols].to_numpy(np.float32)
                    ruls = g["rul"].to_numpy(np.float32)
                    cycs = g["cycle"].to_numpy(int)
                    for i in range(len(g)):
                        st = max(0, i - seq_len + 1)
                        chunk = vals[st : i + 1]
                        if len(chunk) < seq_len:
                            pad = np.repeat(chunk[:1], seq_len - len(chunk), axis=0)
                            chunk = np.concatenate([pad, chunk], axis=0)
                        seqs.append(chunk)
                        ys.append(float(ruls[i]))
                        es.append(int(str(eid)))
                        cs.append(int(cycs[i]))
                return (
                    np.asarray(seqs, np.float32),
                    np.asarray(ys, np.float32),
                    np.asarray(es, int),
                    np.asarray(cs, int),
                )

            S_tr, sy_tr, _, _ = _seq_windows(df_tr_s[df_tr_s["engine_id"].isin(fit_e)], 20)
            S_te, sy_te, se_te, sc_te = _seq_windows(df_te_s, 20)

            class _GRUReg(nn.Module):
                def __init__(self, d_in: int) -> None:
                    super().__init__()
                    self.gru = nn.GRU(d_in, 32, batch_first=True)
                    self.head = nn.Sequential(nn.Linear(32, 16), nn.GELU(), nn.Linear(16, 1))

                def forward(self, x: torch.Tensor) -> torch.Tensor:
                    out, _ = self.gru(x)
                    return self.head(out[:, -1, :]).squeeze(-1)

            gm = _GRUReg(len(feat_cols))
            opt = torch.optim.AdamW(gm.parameters(), lr=3e-3, weight_decay=1e-4)
            xt = torch.from_numpy(S_tr)
            yt = torch.from_numpy(np.minimum(sy_tr, 125.0))
            rng_g = np.random.default_rng(42)
            for _ in range(10):
                gm.train()
                order = rng_g.permutation(len(yt))
                for s in range(0, len(yt), 128):
                    idx = order[s : s + 128]
                    opt.zero_grad(set_to_none=True)
                    loss = nn.functional.mse_loss(gm(xt[idx]), yt[idx])
                    loss.backward()
                    opt.step()
            gm.eval()
            with torch.no_grad():
                gp_te = np.maximum(0.0, gm(torch.from_numpy(S_te)).numpy())
            gdf = pd.DataFrame({"e": se_te, "c": sc_te, "yt": sy_te, "yp": gp_te}).sort_values("c").groupby("e", as_index=False).last()
            gu_yt = gdf["yt"].to_numpy(np.float64)
            gu_yp = gdf["yp"].to_numpy(np.float64)
            entry["gru_fd001_unit_final"] = {
                "rmse": float(np.sqrt(np.mean((gu_yp - gu_yt) ** 2))),
                "mae": float(np.mean(np.abs(gu_yp - gu_yt))),
                "phm08_score": phm08_asymmetric_score(gu_yt, gu_yp),
                "epochs": 10,
                "params": int(sum(p.numel() for p in gm.parameters() if p.requires_grad)),
            }
        out_subs[subset] = entry

    res = {"stage": "cmapss_scaled_conformal_and_gru", "subsets": out_subs}
    out_p = Path("artifacts/runs/stage4_cmapss/cmapss_advanced.json")
    out_p.write_text(json.dumps(res, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return res


def run_cwru_severity_disjoint() -> dict[str, Any]:
    """Train CWRU CNN on 0.007" faults (+ normal 0-1 HP), test on UNSEEN 0.014" faults (+ normal 2-3 HP)."""
    from scipy.io import loadmat

    files_dir, _ = download_cwru_subset(Path("data/raw"))
    tr_x, tr_y, te_x, te_y = [], [], [], []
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
            if is_train:
                tr_x.append(seg[None, :])
                tr_y.append(cls_i)
            elif is_test:
                te_x.append(seg[None, :])
                te_y.append(cls_i)

    X_tr = np.asarray(tr_x, np.float32)
    y_tr = np.asarray(tr_y, np.int64)
    X_te = np.asarray(te_x, np.float32)
    y_te = np.asarray(te_y, np.int64)
    mu, sd = float(np.mean(X_tr)), float(max(np.std(X_tr), 1e-6))
    X_tr_s = (X_tr - mu) / sd
    X_te_s = (X_te - mu) / sd

    class _VibEnc(nn.Module):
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
            self.head = nn.Linear(hidden * 4, len(CWRU_CLASSES))

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            h = self.backbone(x)
            return self.head(torch.cat([h.mean(dim=-1), h.amax(dim=-1)], dim=-1))

    per_seed = []
    for seed in (17, 42, 88):
        seed_everything(seed)
        mdl = _VibEnc(hidden=32)
        opt = torch.optim.AdamW(mdl.parameters(), lr=2e-3, weight_decay=1e-4)
        xt, yt = torch.from_numpy(X_tr_s), torch.from_numpy(y_tr)
        rng = np.random.default_rng(seed)
        for _ in range(12):
            mdl.train()
            order = rng.permutation(len(y_tr))
            for s in range(0, len(y_tr), 32):
                idx = order[s : s + 32]
                opt.zero_grad(set_to_none=True)
                loss = nn.functional.cross_entropy(mdl(xt[idx]), yt[idx])
                loss.backward()
                opt.step()
        mdl.eval()
        with torch.no_grad():
            pred = np.argmax(mdl(torch.from_numpy(X_te_s)).numpy(), axis=1)
        per_seed.append(
            {
                "seed": seed,
                "macro_f1": float(f1_score(y_te, pred, average="macro", zero_division=0)),
                "balanced_acc": float(balanced_accuracy_score(y_te, pred)),
            }
        )
    f1s = [r["macro_f1"] for r in per_seed]
    summary = {
        "stage": "cwru_severity_disjoint_007_to_014",
        "split_policy": "train: 0.007in faults (all loads) + normal (0-1 HP); test: UNSEEN 0.014in faults (all loads) + normal (2-3 HP)",
        "n_train": int(len(y_tr)),
        "n_test": int(len(y_te)),
        "macro_f1_mean": float(np.mean(f1s)),
        "macro_f1_std": float(np.std(f1s, ddof=1)),
        "per_seed": per_seed,
        "caveat": "Tests unseen fault diameter severity generalization on same test rig (NOT cross-machine field generalization).",
    }
    out_p = Path("artifacts/runs/stage7_cwru_transfer/cwru_severity_disjoint.json")
    out_p.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return summary


def export_verified_bundle() -> dict[str, Any]:
    """Export real trained cnn1d_seed42 + scaler + fitted v1.1 calibrator + quality + selective policy into LocalModelRegistry."""
    ds = load_hydraulic_cached(Path("data/raw/uci_hydraulic_447/extracted"), block_size=20)
    sp = load_split_manifest(Path("artifacts/runs/stage1_uci447_seed42/split_manifest.json"))
    ckpt = Path("artifacts/runs/stage2_uci447_seed42/checkpoints/cnn1d_seed42/best.pt")
    scaler_p = Path("artifacts/runs/stage2_uci447_seed42/checkpoints/cnn1d_seed42/scaler.json")
    scaler = ChannelScaler.from_dict(json.loads(scaler_p.read_text(encoding="utf-8")))

    sid_to_idx = {s: i for i, s in enumerate(ds.sample_ids)}
    tr_idx = [sid_to_idx[s] for s in sp.train_ids]
    ca_idx = [sid_to_idx[s] for s in sp.calibration_ids]
    qmon = QualityMonitor.fit_from_train(ds.channel_arrays, ds.channel_masks, tr_idx, HYDRAULIC_CHANNEL_ORDER)
    _, q_cal = qmon.score_batch(ds.channel_arrays, ds.channel_masks, ca_idx)

    sc_arr, sc_msk = scaler.transform_channels(ds.channel_arrays, ds.channel_masks)
    cx, cm = build_multirate_tensors(sc_arr, sc_msk, HYDRAULIC_CHANNEL_ORDER, ca_idx, target_len=120)
    xc, mc = _stacked(cx, cm)
    mdl = CompactCNN1D(len(HYDRAULIC_CHANNEL_ORDER), HYDRAULIC_CLASS_MAP, hidden_dim=48)
    mdl.load_state_dict(torch.load(ckpt, map_location="cpu", weights_only=False)["model_state"])
    mdl.eval()
    with torch.no_grad():
        ca_lg = {c: v.numpy() for c, v in mdl(xc, mc).items()}
    y_ca_raw = {c: ds.targets.loc[sp.calibration_ids, c].astype(str).tolist() for c in HYDRAULIC_COMPONENTS}
    y_ca_enc = encode_targets({c: list(v) for c, v in y_ca_raw.items()}, HYDRAULIC_CLASS_MAP)

    cal = TemperatureCalibrator.fit(ca_lg, y_ca_enc, t_min=0.35, reg_lambda=0.01)
    cal_p = cal.transform_logits(ca_lg)
    pol, pol_info = SelectivePolicy.tune_on_calibration(cal_p, y_ca_enc, q_cal, target_risk=0.05, min_coverage=0.45)

    stage_dir = Path("artifacts/tmp/bundle_staging")
    stage_dir.mkdir(parents=True, exist_ok=True)
    cal_path = stage_dir / "calibration.json"
    cal_path.write_text(
        json.dumps(
            {
                "version": "temp_scale_v1_1_reg",
                "temperatures": cal.temperatures,
                "selective_policy": {
                    "min_confidence": pol.min_confidence,
                    "min_mean_valid_fraction": pol.min_mean_valid_fraction,
                    "max_flagged_channels_ratio": pol.max_flagged_channels_ratio,
                    "version": pol.version,
                },
                "cal_info": pol_info,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    q_path = stage_dir / "quality_bounds.json"
    q_path.write_text(
        json.dumps(
            {
                ch: {
                    "low": b.low,
                    "high": b.high,
                    "sat_low": b.sat_low,
                    "sat_high": b.sat_high,
                    "min_std": b.min_std,
                }
                for ch, b in qmon.bounds.items()
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )

    src_files = {
        "best.pt": ckpt,
        "scaler.json": scaler_p,
        "calibration.json": cal_path,
        "quality_bounds.json": q_path,
    }
    bundle = ModelBundle(
        model_id="cnn1d_uci447",
        model_version="1.1.0",
        task="multicomponent_diagnosis",
        dataset_id="uci_hydraulic_447",
        acquisition_type=AcquisitionType.REAL_LAB_RIG,
        architecture="CompactCNN1D(hidden=48,target_len=120)",
        config_digest=sha256_canonical({"hidden": 48, "target_len": 120, "seed": 42}),
        preprocessing_hash=scaler.fit_hash(),
        calibration_hash=sha256_canonical(cal.temperatures),
        split_hash=sp.sha256,
        class_map=HYDRAULIC_CLASS_MAP,
        metrics={"test_mean_macro_f1": 0.7616, "cal_info": pol_info},
        environment={"torch": torch.__version__},
        files_sha256={k: sha256_file(p) for k, p in src_files.items()},
        model_card_path="docs/MODEL_CARD.md",
        created_at=datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
    ).sealed()

    reg_root = Path("artifacts/registry")
    if (reg_root / "bundles" / "cnn1d_uci447__1.1.0").exists():
        import shutil

        shutil.rmtree(reg_root / "bundles" / "cnn1d_uci447__1.1.0")
    reg = LocalModelRegistry(reg_root)
    reg.register(bundle, src_files)
    reg.promote("cnn1d_uci447", "1.1.0")
    verified = reg.active_bundle()
    assert verified is not None
    return {
        "status": "OK",
        "registry_root": str(reg_root),
        "model_id": verified.model_id,
        "model_version": verified.model_version,
        "bundle_digest": verified.bundle_digest,
        "temperatures": cal.temperatures,
        "selective_min_conf": pol.min_confidence,
    }


def run_sustained_stream_bench(n_cycles: int = 500) -> dict[str, Any]:
    """Sustained local-host streaming bench: ring buffer -> FastAPI /v1/diagnose -> WAL SQLite -> RSS & integrity check."""
    torch.set_num_threads(1)
    reg = LocalModelRegistry(Path("artifacts/registry"))
    b = reg.active_bundle()
    assert b is not None
    bdir = reg.bundle_dir(b.model_id, b.model_version)
    mdl = CompactCNN1D(len(HYDRAULIC_CHANNEL_ORDER), HYDRAULIC_CLASS_MAP, hidden_dim=48)
    mdl.load_state_dict(torch.load(bdir / "best.pt", map_location="cpu", weights_only=False)["model_state"])
    scaler = ChannelScaler.from_dict(json.loads((bdir / "scaler.json").read_text(encoding="utf-8")))
    cal_data = json.loads((bdir / "calibration.json").read_text(encoding="utf-8"))
    cal = TemperatureCalibrator(cal_data["temperatures"], version=cal_data["version"])
    ps = cal_data["selective_policy"]
    pol = SelectivePolicy(ps["min_confidence"], ps["min_mean_valid_fraction"], ps["max_flagged_channels_ratio"], ps["version"])

    db_path = Path("artifacts/tmp/stream_bench.db")
    if db_path.exists():
        db_path.unlink()
    store = SQLiteAuditStore(db_path)
    state = LoadedModelState(b.model_id, sha256_file(bdir / "best.pt"), mdl, scaler, 120, calibrator=cal, policy=pol)
    app = create_app(models={b.model_id: state}, auth_mode="local_only", rate_limit_per_min=10000, audit_store=store)
    client = TestClient(app)
    buf = AssetStreamBuffer("rig_local_bench", max_size=64, expected_units={"PS1": "bar"})

    proc = psutil.Process(os.getpid())
    rss_start = float(proc.memory_info().rss / (1024 * 1024))
    lats = []
    abstained = 0
    rng = np.random.default_rng(42)

    t_all = time.perf_counter()
    for i in range(n_cycles):
        buf.ingest(TelemetryEvent("rig_local_bench", "PS1", i, float(i * 60), float(i * 60), 160.0, "bar"))
        payload = {
            "sample_id": f"sb_{i:04d}",
            "dataset_id": "uci_hydraulic_447",
            "observed_until": float((i + 1) * 60.0),
            "channels": {
                ch: [float(v) for v in rng.normal(scaler.means[ch], scaler.stds[ch], 20)]
                for ch in HYDRAULIC_CHANNEL_ORDER
            },
            "sampling_rates": {ch: HYDRAULIC_CHANNELS[ch].sampling_rate_hz for ch in HYDRAULIC_CHANNEL_ORDER},
            "units": {ch: HYDRAULIC_CHANNELS[ch].unit for ch in HYDRAULIC_CHANNEL_ORDER},
            "synthetic_or_demo": True,
        }
        t0 = time.perf_counter()
        resp = client.post("/v1/diagnose", json=payload)
        lats.append((time.perf_counter() - t0) * 1000.0)
        assert resp.status_code == 200
        if resp.json()["abstain"]:
            abstained += 1
    total_s = time.perf_counter() - t_all
    rss_end = float(proc.memory_info().rss / (1024 * 1024))
    chain_ok, chain_msg = store.verify_integrity_chain()
    n_db = store.count_predictions()
    store.close()
    assert chain_ok and n_db == n_cycles

    arr = np.asarray(lats, dtype=np.float64)
    report = {
        "scope": "local_host_cpu_sustained_api_plus_sqlite_stream_NOT_external_edge_device",
        "n_cycles": n_cycles,
        "total_s": float(total_s),
        "throughput_cycles_per_s": float(n_cycles / max(total_s, 1e-9)),
        "e2e_p50_ms": float(np.percentile(arr, 50)),
        "e2e_p95_ms": float(np.percentile(arr, 95)),
        "e2e_p99_ms": float(np.percentile(arr, 99)),
        "abstained_count": abstained,
        "rss_start_mb": rss_start,
        "rss_end_mb": rss_end,
        "rss_delta_mb": float(rss_end - rss_start),
        "sqlite_rows": n_db,
        "sqlite_chain_ok": chain_ok,
        "sqlite_chain_msg": chain_msg,
    }
    out_p = Path("artifacts/benchmarks/sustained_stream_bench.json")
    out_p.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def run_v13_balanced_fusion() -> dict[str, Any]:
    """Protocol v1.3: aug_prob=0.30, epochs=24, 3 seeds (17,42,88) testing clean+shift retention."""
    ds = load_hydraulic_cached(Path("data/raw/uci_hydraulic_447/extracted"), block_size=20)
    sp = load_split_manifest(Path("artifacts/runs/stage1_uci447_seed42/split_manifest.json"))
    sid_to_idx = {s: i for i, s in enumerate(ds.sample_ids)}
    idx_map = {s: [sid_to_idx[sid] for sid in getattr(sp, f"{s}_ids")] for s in ("train", "validation", "calibration", "test")}
    scaler = ChannelScaler.fit(ds.channel_arrays, ds.channel_masks, idx_map["train"], sp.train_ids, HYDRAULIC_CHANNEL_ORDER)
    sc_arr, sc_msk = scaler.transform_channels(ds.channel_arrays, ds.channel_masks)
    qmon = QualityMonitor.fit_from_train(ds.channel_arrays, ds.channel_masks, idx_map["train"], HYDRAULIC_CHANNEL_ORDER)
    y_raw = {s: {c: ds.targets.loc[getattr(sp, f"{s}_ids"), c].astype(str).tolist() for c in HYDRAULIC_COMPONENTS} for s in idx_map}
    y_enc = {s: encode_targets({c: list(v) for c, v in y_raw[s].items()}, HYDRAULIC_CLASS_MAP) for s in idx_map}
    cw = compute_train_class_weights(y_enc["train"], HYDRAULIC_CLASS_MAP)
    y_tr_t = {c: torch.from_numpy(y_enc["train"][c]) for c in HYDRAULIC_COMPONENTS}

    t_stack, q_mats, q_sums = {}, {}, {}
    for s_name, idxs in idx_map.items():
        sx, sm = build_multirate_tensors(sc_arr, sc_msk, HYDRAULIC_CHANNEL_ORDER, idxs, target_len=60)
        t_stack[s_name] = _stacked(sx, sm)
        qb, qs = qmon.score_batch(ds.channel_arrays, ds.channel_masks, idxs)
        q_mats[s_name] = torch.from_numpy(qb)
        q_sums[s_name] = qs

    te_raw_sub = {ch: ds.channel_arrays[ch][idx_map["test"]] for ch in HYDRAULIC_CHANNEL_ORDER}
    te_msk_sub = {ch: ds.channel_masks[ch][idx_map["test"]] for ch in HYDRAULIC_CHANNEL_ORDER}
    te_sc_sub = {ch: sc_arr[ch][idx_map["test"]] for ch in HYDRAULIC_CHANNEL_ORDER}
    te_sc_msk_sub = {ch: sc_msk[ch][idx_map["test"]] for ch in HYDRAULIC_CHANNEL_ORDER}
    corr_cache = {}
    for cspec in MATRIX_CORRUPTIONS:
        cx_sc, cm_sc, _ = apply_corruption(te_sc_sub, te_sc_msk_sub, cspec)
        cx_raw, cm_raw, _ = apply_corruption(te_raw_sub, te_msk_sub, cspec)
        sx_c, sm_c = build_multirate_tensors(cx_sc, cm_sc, HYDRAULIC_CHANNEL_ORDER, list(range(len(idx_map["test"]))), target_len=60)
        xc_t, mc_t = _stacked(sx_c, sm_c)
        qc_np, qc_s = qmon.score_batch(cx_raw, cm_raw, list(range(len(idx_map["test"]))))
        corr_cache[cspec.name] = (xc_t, mc_t, torch.from_numpy(qc_np), qc_s)

    modes = ("concat", "mask_only", "quality_gated")
    results: dict[str, dict[str, list[dict[str, Any]]]] = {m: {"clean": [], **{c.name: [] for c in MATRIX_CORRUPTIONS}} for m in modes}
    X_tr, M_tr = t_stack["train"]
    X_va, M_va = t_stack["validation"]
    X_ca, M_ca = t_stack["calibration"]
    X_te, M_te = t_stack["test"]

    for seed in (17, 42, 88):
        for mode in modes:
            seed_everything(seed)
            mdl = FusionDiagnosticModel(17, HYDRAULIC_CLASS_MAP, mode=mode, emb_dim=16, quality_dim=6, dropout=0.15)
            opt = torch.optim.AdamW(mdl.parameters(), lr=3e-3, weight_decay=1e-4)
            crit = MaskedMultiTaskLoss(list(HYDRAULIC_COMPONENTS), class_weights=cw)
            rng = np.random.default_rng(seed + 2000)
            best_f1, best_st = -1.0, {k: v.detach().clone() for k, v in mdl.state_dict().items()}
            for _ in range(24):
                mdl.train()
                order = rng.permutation(X_tr.shape[0])
                for s in range(0, X_tr.shape[0], 32):
                    bi = order[s : s + 32]
                    xb_t, mb_t, qb_t = _augment_batch_with_live_quality(X_tr[bi], M_tr[bi], q_mats["train"][bi], rng, aug_prob=0.30)
                    opt.zero_grad(set_to_none=True)
                    lg = mdl(xb_t, mb_t, qb_t if mode == "quality_gated" else None)
                    loss, _ = crit(lg, {c: y_tr_t[c][bi] for c in HYDRAULIC_COMPONENTS})
                    loss.backward()
                    torch.nn.utils.clip_grad_norm_(mdl.parameters(), 2.0)
                    opt.step()
                mdl.eval()
                with torch.no_grad():
                    va_lg = mdl(X_va, M_va, q_mats["validation"] if mode == "quality_gated" else None)
                va_p = {c: softmax_np(va_lg[c].numpy()) for c in HYDRAULIC_COMPONENTS}
                sc_val = float(
                    np.mean(
                        [
                            float(
                                f1_score(
                                    y_enc["validation"][c][y_enc["validation"][c] != IGNORE_LABEL_INDEX],
                                    np.argmax(va_p[c][y_enc["validation"][c] != IGNORE_LABEL_INDEX], axis=1),
                                    average="macro",
                                    zero_division=0,
                                )
                            )
                            for c in HYDRAULIC_COMPONENTS
                        ]
                    )
                )
                if sc_val > best_f1:
                    best_f1 = sc_val
                    best_st = {k: v.detach().clone() for k, v in mdl.state_dict().items()}
            mdl.load_state_dict(best_st)
            mdl.eval()
            with torch.no_grad():
                ca_lg = {c: v.numpy() for c, v in mdl(X_ca, M_ca, q_mats["calibration"] if mode == "quality_gated" else None).items()}
                te_lg = {c: v.numpy() for c, v in mdl(X_te, M_te, q_mats["test"] if mode == "quality_gated" else None).items()}
            cal = TemperatureCalibrator.fit(ca_lg, y_enc["calibration"], t_min=0.35, reg_lambda=0.01)
            ca_p = cal.transform_logits(ca_lg)
            te_p = cal.transform_logits(te_lg)
            pol, _ = SelectivePolicy.tune_on_calibration(ca_p, y_enc["calibration"], q_sums["calibration"], target_risk=0.05, min_coverage=0.50)
            ev_cl = evaluate_multicomponent(y_raw["test"], te_p, HYDRAULIC_CLASS_MAP)
            sel_cl = _eval_split_selective(te_p, y_enc["test"], q_sums["test"], pol)
            results[mode]["clean"].append({"seed": seed, "f1": ev_cl["mean_macro_f1"], "aurc": sel_cl["aurc"], "cov": sel_cl["coverage"]})
            for cspec in MATRIX_CORRUPTIONS:
                xc_t, mc_t, qc_t, qc_s = corr_cache[cspec.name]
                with torch.no_grad():
                    diag = mdl.forward_with_diagnostics(xc_t, mc_t, qc_t if mode == "quality_gated" else None)
                lc = diag["logits"]
                assert isinstance(lc, dict)
                pc = cal.transform_logits({c: v.numpy() for c, v in lc.items()})
                ec = evaluate_multicomponent(y_raw["test"], pc, HYDRAULIC_CLASS_MAP)
                sc_ev = _eval_split_selective(pc, y_enc["test"], qc_s, pol)
                results[mode][cspec.name].append({"seed": seed, "f1": ec["mean_macro_f1"], "aurc": sc_ev["aurc"], "cov": sc_ev["coverage"]})

    agg = {
        mode: {
            cond: {
                "f1_mean": float(np.mean([r["f1"] for r in rows])),
                "f1_std": float(np.std([r["f1"] for r in rows], ddof=1)),
                "aurc_mean": float(np.mean([r["aurc"] for r in rows])),
                "aurc_std": float(np.std([r["aurc"] for r in rows], ddof=1)),
                "cov_mean": float(np.mean([r["cov"] for r in rows])),
            }
            for cond, rows in cmap.items()
        }
        for mode, cmap in results.items()
    }
    summary = {
        "protocol_id": "MSX-PROTO-2026-12-20-v1.3-balanced-aug30-ep24",
        "dataset_id": "uci_hydraulic_447",
        "split_hash": sp.sha256,
        "aug_prob": 0.30,
        "epochs": 24,
        "seeds": [17, 42, 88],
        "aggregated": agg,
    }
    out_d = Path("artifacts/runs/matrix_uci447_v13_bal")
    out_d.mkdir(parents=True, exist_ok=True)
    (out_d / "v13_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return summary


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("task", choices=["cmapss_advanced", "cwru_severity", "export_bundle", "stream_bench", "v13_fusion"])
    args = ap.parse_args()
    if args.task == "cmapss_advanced":
        print(json.dumps(run_cmapss_advanced(), indent=2))
    elif args.task == "cwru_severity":
        print(json.dumps(run_cwru_severity_disjoint(), indent=2))
    elif args.task == "export_bundle":
        print(json.dumps(export_verified_bundle(), indent=2))
    elif args.task == "stream_bench":
        print(json.dumps(run_sustained_stream_bench(500), indent=2))
    elif args.task == "v13_fusion":
        s = run_v13_balanced_fusion()
        for cond in ("clean", "missing_6ch", "noise_0_5", "bias_drift_1_0", "compound_sev_0_8", "all_missing"):
            print(cond, {m: f"F1={s['aggregated'][m][cond]['f1_mean']:.3f} AURC={s['aggregated'][m][cond]['aurc_mean']:.3f}" for m in ("concat", "mask_only", "quality_gated")})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
