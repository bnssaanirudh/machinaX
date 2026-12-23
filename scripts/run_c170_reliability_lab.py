"""Run real Phase XVII Reliability Lab qualification against active cnn1d_uci447@1.1.0 (C162-C165, C170)."""

from __future__ import annotations

import json
from pathlib import Path

from machinasense.reliability.drift import compute_channel_drift
from machinasense.reliability.fault_lab import FaultInjectionSpec, run_reliability_lab_sweep
from machinasense.reliability.shadow import compare_shadow_predictions
from machinasense.serving.diagnostic_service import DiagnosticService
from machinasense.serving.pipeline import load_recorded_hydraulic_cycle

OUT_DIR = Path("artifacts/qualification/qual_20261222_p17")
OUT_JSON = OUT_DIR / "reliability_lab_report.json"


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    svc = DiagnosticService.from_default_registry(allow_unverified_empty=False)
    st = svc.select_model()
    n_cycles = 24
    cycles = [load_recorded_hydraulic_cycle(cycle_index=i) for i in range(n_cycles)]
    acq_type = str(cycles[0]["acquisition_type"])

    specs = [
        FaultInjectionSpec(mode="clean", severity=0.0, seed=42),
        FaultInjectionSpec(mode="gaussian_noise", severity=0.3, seed=42),
        FaultInjectionSpec(mode="gaussian_noise", severity=0.8, seed=42),
        FaultInjectionSpec(mode="drop_channels", severity=0.35, seed=42),
        FaultInjectionSpec(mode="drop_channels", severity=0.70, seed=42),
        FaultInjectionSpec(mode="bias_drift", severity=0.5, seed=42),
        FaultInjectionSpec(mode="stuck_flatline", severity=0.5, seed=42),
        FaultInjectionSpec(mode="clip_saturation", severity=0.6, seed=42),
        FaultInjectionSpec(mode="packet_dropout", severity=0.5, seed=42),
        FaultInjectionSpec(mode="timestamp_jitter", severity=0.5, seed=42),
        FaultInjectionSpec(mode="all_missing", severity=1.0, seed=42),
    ]
    sweep = run_reliability_lab_sweep(diag_svc=svc, cycles=cycles, modes=specs)

    # Drift probe: clean held-out cycle vs +4 sigma synthetic bias shift
    clean_pts = [
        {"sensor_id": ch, "value": v}
        for ch, vals in cycles[0]["channels"].items()
        for v in vals
        if v is not None
    ]
    shifted_pts = [
        {"sensor_id": pt["sensor_id"], "value": float(pt["value"]) + 4.0 * max(1e-3, float(st.scaler.stds.get(pt["sensor_id"], 1.0)))}
        for pt in clean_pts
    ]
    drift_clean = compute_channel_drift(clean_pts, st.scaler)
    drift_shifted = compute_channel_drift(shifted_pts, st.scaler)

    # Self-parity shadow check on 5 cycles (verifies zero drift on repeated deterministic inference)
    p_recs = []
    s_recs = []
    for i in range(5):
        pr, _ = svc.diagnose(
            sample_id=f"p17_p_{i}", work_unit_id="p17_lab", dataset_id=cycles[i]["dataset_id"],
            group_id="p17_lab", observed_until=float(i + 1) * 60.0,
            channels=cycles[i]["channels"], masks=cycles[i]["masks"],
        )
        sr, _ = svc.diagnose(
            sample_id=f"p17_s_{i}", work_unit_id="p17_lab", dataset_id=cycles[i]["dataset_id"],
            group_id="p17_lab", observed_until=float(i + 1) * 60.0,
            channels=cycles[i]["channels"], masks=cycles[i]["masks"],
        )
        p_recs.append(pr.model_dump(mode="json"))
        s_recs.append(sr.model_dump(mode="json"))
    shadow_parity = compare_shadow_predictions(p_recs, s_recs)

    report = {
        "phase": "XVII_reliability_lab_c161_c170",
        "acquisition_type_base": acq_type,
        "model_id": st.model_id,
        "model_hash": st.model_hash,
        "sweep": sweep,
        "drift_probe": {"clean": drift_clean, "shifted_plus_4sigma": drift_shifted},
        "shadow_self_parity": shadow_parity,
        "caveat": "All fault-injected rows are synthetic perturbations on held-out cycles; NOT physical field failures or early warnings.",
    }
    OUT_JSON.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for row in sweep["modes"]:
        m = row["metrics"]
        print(
            f"{row['mode']:18s} sev={row['severity']:.2f} cov={m['coverage']:.3f} "
            f"abst={m['abstention_rate']:.3f} conf={m['mean_joint_confidence']:.3f} "
            f"valid={m['mean_valid_fraction']:.3f} p50={row['latency_p50_ms']:.2f}ms all_unk={row['all_unknown']}"
        )
    print(f"DRIFT clean={drift_clean['status']} max_z={drift_clean['max_abs_z_shift']} | shifted={drift_shifted['status']} max_z={drift_shifted['max_abs_z_shift']}")
    print(f"SHADOW parity={shadow_parity['status']} max_delta={shadow_parity['max_abs_prob_delta']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
