"""Recompute NASA C-MAPSS FD001-FD004 prospective early-warning metrics after C156 bug fix.

Compares historical pre-fix (preserved in artifacts/runs/phase12_research/phase12_summary.json)
against corrected ProspectiveEarlyWarningMonitor requiring 0 < RUL <= 2 * warning_horizon_cycles.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from machinasense.data.cmapss import parse_cmapss_train
from machinasense.prognostics.early_warning import ProspectiveEarlyWarningMonitor

OUT_JSON = Path("artifacts/qualification/qual_20261222_v04/c156_early_warning_recompute.json")
HIST_PHASE12 = Path("artifacts/runs/phase12_research/phase12_summary.json")


def main() -> int:
    data_root = Path("data/raw/nasa_cmapss/extracted")
    hist = json.loads(HIST_PHASE12.read_text(encoding="utf-8")) if HIST_PHASE12.is_file() else {}
    hist_ew = hist.get("C119_cmapss_early_warning", {})

    results: dict[str, Any] = {}
    for subset in ("FD001", "FD002", "FD003", "FD004"):
        tp = data_root / f"train_{subset}.txt"
        if not tp.is_file():
            results[subset] = {"status": "missing_raw_file"}
            continue
        df = parse_cmapss_train(tp)
        engines = sorted(df["engine_id"].unique().tolist())
        rng = np.random.default_rng(42)
        perm = rng.permutation(engines)
        n_tr = int(0.8 * len(engines))
        tr_ids = set(perm[:n_tr].tolist())
        feat_cols = [c for c in df.columns if c.startswith("setting_") or c.startswith("sensor_")]

        tr_list, te_list = [], []
        for eid in engines:
            sub = df[df["engine_id"] == eid].sort_values("cycle")
            x = sub[feat_cols].to_numpy(dtype=np.float32)
            rul = sub["rul"].to_numpy(dtype=np.float32)
            if eid in tr_ids:
                tr_list.append((x, rul))
            else:
                te_list.append((str(eid), x, rul))

        mon = ProspectiveEarlyWarningMonitor(warning_horizon_cycles=30, baseline_cycles=15, threshold=0.6)
        mon.fit(tr_list)
        corr = mon.evaluate_engines(te_list)

        # Also export one representative FD001 test engine trajectory for real UI RUL visualization (C156)
        sample_traj = None
        if subset == "FD001" and te_list:
            s_eid, s_x, s_rul = te_list[0]
            s_haz = mon.score_engine(s_x)
            sample_traj = {
                "engine_id": f"FD001_E{s_eid}",
                "acquisition_type": "simulated_trajectory",
                "warning_horizon_cycles": 30,
                "threshold": 0.6,
                "cycles": [
                    {
                        "cycle": int(i + 1),
                        "causal_hazard_prob": round(float(s_haz[i]), 4),
                        "retrospective_true_rul": round(float(s_rul[i]), 1),
                    }
                    for i in range(len(s_rul))
                ],
            }

        prev = hist_ew.get(subset)
        results[subset] = {
            "historical_pre_fix": prev,
            "corrected_post_fix": corr,
            "sample_engine_trajectory": sample_traj,
        }
        print(
            f"{subset}: pre_det={prev.get('detection_rate') if prev else None} -> "
            f"post_det={corr['detection_rate']}, pre_lead={prev.get('lead_time_median_cycles') if prev else None} -> "
            f"post_lead={corr['lead_time_median_cycles']}, fa_per_healthy={corr['false_alert_rate_per_healthy_cycle']}",
            flush=True,
        )

    out = {
        "ticket": "C156_early_warning_bug_fix",
        "bug_fixed": "src/machinasense/prognostics/early_warning.py line 85 counted ANY early false alarm (rul > 0) as detected=True; corrected to strictly 0 < RUL <= 2 * warning_horizon_cycles + monotonic RUL check.",
        "acquisition_type": "simulated_trajectory",
        "subsets": results,
    }
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
