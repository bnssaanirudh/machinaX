"""Deterministic fault-injection Reliability Lab & risk-coverage evaluator (C162, C163).

Evaluates the REAL DiagnosticService and SelectivePolicy under controlled synthetic sensor
perturbations (explicitly labeled synthetic_perturbation=True) without mutating historical runs.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np

from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_CLASS_MAP
from machinasense.hashing import sha256_canonical
from machinasense.serving.diagnostic_service import DiagnosticService

FaultMode = Literal[
    "clean",
    "drop_channels",
    "all_missing",
    "gaussian_noise",
    "bias_drift",
    "stuck_flatline",
    "clip_saturation",
    "packet_dropout",
    "timestamp_jitter",
]

FAULT_MODES: tuple[FaultMode, ...] = (
    "clean",
    "drop_channels",
    "all_missing",
    "gaussian_noise",
    "bias_drift",
    "stuck_flatline",
    "clip_saturation",
    "packet_dropout",
    "timestamp_jitter",
)


@dataclass(frozen=True)
class FaultInjectionSpec:
    mode: FaultMode
    severity: float = 0.5  # normalized [0.0, 1.0]
    seed: int = 42


def apply_fault_injection(
    channels: dict[str, list[float | None]],
    masks: dict[str, list[bool]] | None,
    spec: FaultInjectionSpec,
) -> tuple[dict[str, list[float | None]], dict[str, list[bool]], dict[str, Any]]:
    """Apply one deterministic labeled sensor corruption to a cycle copy."""
    if spec.mode not in FAULT_MODES:
        raise ValueError(f"Unsupported fault mode '{spec.mode}'. Allowed: {FAULT_MODES}")
    sev = max(0.0, min(1.0, float(spec.severity)))
    rng = np.random.default_rng(spec.seed)
    out_ch: dict[str, list[float | None]] = {}
    out_msk: dict[str, list[bool]] = {}
    affected: list[str] = []

    for ch in HYDRAULIC_CHANNEL_ORDER:
        vals = list(channels.get(ch, []))
        m_in = list(masks[ch]) if (masks and ch in masks) else [v is not None for v in vals]
        out_ch[ch] = vals
        out_msk[ch] = m_in

    if spec.mode == "clean":
        return out_ch, out_msk, {"mode": "clean", "severity": 0.0, "affected_channels": [], "synthetic_perturbation": False}

    if spec.mode == "all_missing":
        for ch in HYDRAULIC_CHANNEL_ORDER:
            n = len(out_ch[ch])
            out_ch[ch] = [None] * n
            out_msk[ch] = [False] * n
            affected.append(ch)
    elif spec.mode == "drop_channels":
        k = max(1, min(len(HYDRAULIC_CHANNEL_ORDER), int(round(sev * len(HYDRAULIC_CHANNEL_ORDER)))))
        chosen = sorted(rng.choice(list(HYDRAULIC_CHANNEL_ORDER), size=k, replace=False).tolist())
        for ch in chosen:
            n = len(out_ch[ch])
            out_ch[ch] = [None] * n
            out_msk[ch] = [False] * n
            affected.append(str(ch))
    elif spec.mode == "gaussian_noise":
        for ch in HYDRAULIC_CHANNEL_ORDER:
            valid_vals = [float(v) for v, m in zip(out_ch[ch], out_msk[ch], strict=True) if m and v is not None]
            scale = max(1e-3, float(np.std(valid_vals)) if len(valid_vals) > 1 else 1.0) * (3.0 * sev)
            new_vals: list[float | None] = []
            for v, m in zip(out_ch[ch], out_msk[ch], strict=True):
                if m and v is not None:
                    new_vals.append(float(v) + float(rng.normal(0.0, scale)))
                else:
                    new_vals.append(None)
            out_ch[ch] = new_vals
            affected.append(ch)
    elif spec.mode == "bias_drift":
        for ch in HYDRAULIC_CHANNEL_ORDER:
            valid_vals = [float(v) for v, m in zip(out_ch[ch], out_msk[ch], strict=True) if m and v is not None]
            scale = max(1e-3, float(np.std(valid_vals)) if len(valid_vals) > 1 else 1.0) * (4.0 * sev)
            n = len(out_ch[ch])
            new_vals = []
            for idx, (v, m) in enumerate(zip(out_ch[ch], out_msk[ch], strict=True)):
                if m and v is not None:
                    ramp = float(idx) / max(1, n - 1)
                    new_vals.append(float(v) + scale * ramp)
                else:
                    new_vals.append(None)
            out_ch[ch] = new_vals
            affected.append(ch)
    elif spec.mode == "stuck_flatline":
        k = max(1, min(len(HYDRAULIC_CHANNEL_ORDER), int(round(max(0.25, sev) * len(HYDRAULIC_CHANNEL_ORDER)))))
        chosen = sorted(rng.choice(list(HYDRAULIC_CHANNEL_ORDER), size=k, replace=False).tolist())
        for ch in chosen:
            first_ok = next((float(v) for v, m in zip(out_ch[ch], out_msk[ch], strict=True) if m and v is not None), 0.0)
            out_ch[ch] = [first_ok] * len(out_ch[ch])
            affected.append(str(ch))
    elif spec.mode == "clip_saturation":
        for ch in HYDRAULIC_CHANNEL_ORDER:
            valid_vals = [float(v) for v, m in zip(out_ch[ch], out_msk[ch], strict=True) if m and v is not None]
            if not valid_vals:
                continue
            lo = float(np.quantile(valid_vals, min(0.45, 0.4 * sev)))
            hi = float(np.quantile(valid_vals, max(0.55, 1.0 - 0.4 * sev)))
            out_ch[ch] = [
                None if (not m or v is None) else float(np.clip(float(v), lo, hi))
                for v, m in zip(out_ch[ch], out_msk[ch], strict=True)
            ]
            affected.append(ch)
    elif spec.mode == "packet_dropout":
        p_drop = min(0.95, max(0.05, sev))
        for ch in HYDRAULIC_CHANNEL_ORDER:
            vals_d: list[float | None] = []
            msk_d: list[bool] = []
            for v, m in zip(out_ch[ch], out_msk[ch], strict=True):
                if m and rng.random() >= p_drop:
                    vals_d.append(v)
                    msk_d.append(True)
                else:
                    vals_d.append(None)
                    msk_d.append(False)
            out_ch[ch] = vals_d
            out_msk[ch] = msk_d
            affected.append(ch)
    elif spec.mode == "timestamp_jitter":
        # Simulated sample-order jitter / small burst reordering inside channel window
        for ch in HYDRAULIC_CHANNEL_ORDER:
            n = len(out_ch[ch])
            if n < 4:
                continue
            swaps = max(1, int(round(sev * n * 0.4)))
            vals_j = list(out_ch[ch])
            msk_j = list(out_msk[ch])
            for _ in range(swaps):
                i = int(rng.integers(0, n - 1))
                j = min(n - 1, i + int(rng.integers(1, max(2, int(n * 0.15)))))
                vals_j[i], vals_j[j] = vals_j[j], vals_j[i]
                msk_j[i], msk_j[j] = msk_j[j], msk_j[i]
            out_ch[ch] = vals_j
            out_msk[ch] = msk_j
            affected.append(ch)

    return out_ch, out_msk, {
        "mode": spec.mode,
        "severity": round(sev, 4),
        "seed": spec.seed,
        "affected_channels": affected,
        "synthetic_perturbation": True,
    }


def compute_risk_coverage_metrics(
    records: list[dict[str, Any]],
    *,
    targets: list[dict[str, str]] | None = None,
    n_bins: int = 10,
) -> dict[str, Any]:
    """Compute selective coverage, abstention rate, AURC (if targets provided), and ECE proxy.

    Abstentions are NEVER counted as correct predictions.
    """
    n = len(records)
    if n == 0:
        return {"n_samples": 0, "coverage": 0.0, "abstention_rate": 0.0, "mean_joint_confidence": 0.0, "aurc": None, "ece_bins": []}

    confs = np.array([float(r["quality"]["joint_min_confidence"]) for r in records], dtype=np.float64)
    abstains = np.array([bool(r["abstain"]) for r in records], dtype=bool)
    coverage = float((~abstains).mean())
    abst_rate = float(abstains.mean())

    # Risk-coverage curve (sorted by descending confidence)
    order = np.argsort(-confs)
    curve: list[dict[str, float]] = []
    aurc: float | None = None
    ece: float | None = None
    nll: float | None = None
    brier: float | None = None
    accepted_acc: float | None = None

    if targets is not None and len(targets) == n:
        correct_exact = np.zeros(n, dtype=np.float64)
        nll_vals: list[float] = []
        brier_vals: list[float] = []
        for i, (r, tgt) in enumerate(zip(records, targets, strict=True)):
            all_ok = True
            for comp, classes in HYDRAULIC_CLASS_MAP.items():
                if comp not in tgt:
                    continue
                probs = r["component_probabilities"][comp]
                true_cls = str(tgt[comp])
                pred_cls = str(max(probs.items(), key=lambda kv: kv[1])[0])
                if pred_cls != true_cls:
                    all_ok = False
                p_true = max(1e-12, float(probs.get(true_cls, 0.0)))
                nll_vals.append(-math.log(p_true))
                brier_vals.append(
                    float(sum((float(probs.get(c, 0.0)) - (1.0 if c == true_cls else 0.0)) ** 2 for c in classes))
                )
            correct_exact[i] = 1.0 if all_ok else 0.0

        nll = round(float(np.mean(nll_vals)), 5) if nll_vals else None
        brier = round(float(np.mean(brier_vals)), 5) if brier_vals else None
        if (~abstains).any():
            accepted_acc = round(float(correct_exact[~abstains].mean()), 5)

        sorted_err = 1.0 - correct_exact[order]
        cum_risk = np.cumsum(sorted_err) / np.arange(1, n + 1, dtype=np.float64)
        aurc = round(float(np.mean(cum_risk)), 5)
        step = max(1, n // min(n, 20))
        for k in range(step, n + 1, step):
            curve.append({"coverage": round(k / n, 4), "risk": round(float(cum_risk[k - 1]), 5)})
        if not curve or curve[-1]["coverage"] < 1.0:
            curve.append({"coverage": 1.0, "risk": round(float(cum_risk[-1]), 5)})

        # ECE across n_bins confidence buckets
        ece_sum = 0.0
        bins_out: list[dict[str, Any]] = []
        edges = np.linspace(0.0, 1.0, n_bins + 1)
        for bi in range(n_bins):
            lo, hi = float(edges[bi]), float(edges[bi + 1])
            mask = (confs >= lo) & (confs <= hi if bi == n_bins - 1 else confs < hi)
            cnt = int(mask.sum())
            if cnt == 0:
                continue
            avg_c = float(confs[mask].mean())
            avg_a = float(correct_exact[mask].mean())
            ece_sum += (cnt / n) * abs(avg_a - avg_c)
            bins_out.append({"bin": f"{lo:.1f}-{hi:.1f}", "count": cnt, "avg_conf": round(avg_c, 4), "avg_acc": round(avg_a, 4)})
        ece = round(float(ece_sum), 5)
    else:
        # Label-free coverage-confidence bins
        bins_out = []
        edges = np.linspace(0.0, 1.0, n_bins + 1)
        for bi in range(n_bins):
            lo, hi = float(edges[bi]), float(edges[bi + 1])
            mask = (confs >= lo) & (confs <= hi if bi == n_bins - 1 else confs < hi)
            cnt = int(mask.sum())
            if cnt > 0:
                bins_out.append({"bin": f"{lo:.1f}-{hi:.1f}", "count": cnt, "abstain_rate": round(float(abstains[mask].mean()), 4)})
        for k in range(max(1, n // min(n, 20)), n + 1, max(1, n // min(n, 20))):
            curve.append({"coverage": round(k / n, 4), "mean_conf": round(float(np.mean(confs[order[:k]])), 4)})

    return {
        "n_samples": n,
        "coverage": round(coverage, 5),
        "abstention_rate": round(abst_rate, 5),
        "accepted_exact_acc": accepted_acc,
        "mean_joint_confidence": round(float(np.mean(confs)), 5),
        "mean_valid_fraction": round(float(np.mean([float(r["quality"]["mean_valid_fraction"]) for r in records])), 5),
        "aurc": aurc,
        "ece": ece,
        "nll": nll,
        "brier": brier,
        "risk_coverage_curve": curve,
        "bins": bins_out,
    }


def run_reliability_lab_sweep(
    *,
    diag_svc: DiagnosticService,
    cycles: list[dict[str, Any]],
    modes: list[FaultInjectionSpec],
    dataset_id: str = "uci_hydraulic_447",
    targets: list[dict[str, str]] | None = None,
    tenant_id: str | None = None,
    asset_id: str | None = None,
) -> dict[str, Any]:
    """Execute reproducible fault-injection sweep through real DiagnosticService."""
    t0 = time.perf_counter()
    results: list[dict[str, Any]] = []
    for spec in modes:
        recs: list[dict[str, Any]] = []
        lat_ms: list[float] = []
        meta_sample: dict[str, Any] = {}
        for idx, cyc in enumerate(cycles):
            per_spec = FaultInjectionSpec(mode=spec.mode, severity=spec.severity, seed=spec.seed + idx)
            c_ch, c_msk, meta = apply_fault_injection(cyc["channels"], cyc.get("masks"), per_spec)
            if idx == 0:
                meta_sample = meta
            rec, _ = diag_svc.diagnose(
                sample_id=f"{cyc.get('sample_id', f'c{idx}')}__{spec.mode}_s{int(spec.severity * 100)}",
                work_unit_id=asset_id or "reliability_lab",
                dataset_id=cyc.get("dataset_id", dataset_id),
                group_id="reliability_lab",
                observed_until=float(idx + 1) * 60.0,
                channels=c_ch,
                masks=c_msk,
                synthetic_or_demo=(spec.mode != "clean") or bool(cyc.get("synthetic_or_demo", False)),
                auth_mode="reliability_lab",
                tenant_id=tenant_id,
                asset_id=asset_id,
                acquisition_type_override=(
                    str(cyc.get("acquisition_type", "real_lab_rig"))
                    if spec.mode == "clean"
                    else f"{cyc.get('acquisition_type', 'real_lab_rig')}_synthetic_{spec.mode}"
                ),
                compute_attribution=False,
            )
            recs.append(rec.model_dump(mode="json"))
            lat_ms.append(float(rec.latency_ms))
        metrics = compute_risk_coverage_metrics(recs, targets=targets)
        results.append(
            {
                "mode": spec.mode,
                "severity": round(spec.severity, 4),
                "seed": spec.seed,
                "synthetic_perturbation": spec.mode != "clean",
                "sample_meta": meta_sample,
                "metrics": metrics,
                "latency_p50_ms": round(float(np.percentile(lat_ms, 50)) if lat_ms else 0.0, 3),
                "latency_p95_ms": round(float(np.percentile(lat_ms, 95)) if lat_ms else 0.0, 3),
                "all_unknown": all(all(v == "UNKNOWN" for v in r["predicted_labels"].values()) for r in recs),
            }
        )

    payload: dict[str, Any] = {
        "schema_version": "1.0.0",
        "model_id": diag_svc.select_model().model_id,
        "model_hash": diag_svc.select_model().model_hash,
        "n_cycles": len(cycles),
        "has_labels": targets is not None and len(targets) == len(cycles),
        "runtime_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "advisory_only": True,
        "actuation_enabled": False,
        "modes": results,
    }
    payload["record_digest"] = sha256_canonical(payload)
    return payload
