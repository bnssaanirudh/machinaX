"""Streamlit local operator-advisory dashboard for MachinaSense-X (C19, C35, C47).

Advisory only: displays cycle-end multi-component diagnosis, uncertainty, abstention state,
sensor quality, alarm history, and strictly SEPARATE tabs for:
- Recorded UCI Hydraulic 447 test-rig replay / Synthetic fixture demo / Upload JSON
- UCI AI4I 2020 (SYNTHETIC tabular interactive advisory predictor — never pooled!)
- NASA C-MAPSS (SIMULATED trajectory RUL results — never pooled!)
- Official CWRU 12 kHz Bearing (real lab test-rig vibration — never pooled!)

Never sends physical commands or prescribes maintenance.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import streamlit as st

from machinasense.data.hydraulic_spec import (
    HYDRAULIC_CHANNEL_ORDER,
    HYDRAULIC_CLASS_SEMANTICS,
    HYDRAULIC_COMPONENTS,
)

st.set_page_config(
    page_title="MachinaSense-X Operator Advisory",
    page_icon="⚙️",
    layout="wide",
)

st.title("MachinaSense-X — Operator Advisory Dashboard")
st.warning(
    "ADVISORY ONLY — Cycle-end diagnosis is NOT early warning. "
    "Abstains (UNKNOWN) when evidence or sensor quality is insufficient. "
    "Never issues commands to physical equipment. Never pools metrics across datasets."
)

mode = st.sidebar.radio(
    "Data / Task Mode",
    options=[
        "Recorded Lab Test-Rig Replay (UCI 447)",
        "Synthetic Fixture Demo",
        "Upload JSON Cycle",
        "AI4I 2020 Tabular (SYNTHETIC)",
        "NASA C-MAPSS RUL (SIMULATED)",
        "CWRU 12 kHz Bearing (Cross-Domain)",
    ],
    help="Strictly separates physical lab rigs, synthetic tabular data, and simulated trajectories.",
)

st.sidebar.markdown("---")
st.sidebar.subheader("Gate Reports")
for gpath in sorted(Path("artifacts/gates").glob("G*.json")):
    gdata = json.loads(gpath.read_text(encoding="utf-8"))
    st.sidebar.text(f"{gpath.stem}: {gdata.get('status', 'UNKNOWN')}")


@st.cache_resource
def _load_ai4i_demo_model():
    """Fit lightweight balanced RF strictly on AI4I train split for interactive C35 demo."""
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.model_selection import train_test_split
    from sklearn.preprocessing import StandardScaler

    from machinasense.data.ai4i import build_ai4i_fixture, prepare_ai4i_features

    real_csv = Path("data/raw/uci_ai4i_601/extracted/ai4i2020.csv")
    if real_csv.is_file():
        df = pd.read_csv(real_csv)
        source_label = "uci_ai4i_601 (10,000 rows, SYNTHETIC dataset)"
    else:
        fix_csv = build_ai4i_fixture(Path("artifacts/tmp/ai4i_ui_fixture"), n_rows=300, seed=42)
        df = pd.read_csv(fix_csv)
        source_label = "fixture_ai4i (300 rows, SYNTHETIC fixture)"
    X_df, y_s = prepare_ai4i_features(df)
    X_tr, _, y_tr, _ = train_test_split(
        X_df.to_numpy(), y_s.to_numpy(), test_size=0.3, random_state=42, stratify=y_s.to_numpy()
    )
    scaler = StandardScaler().fit(X_tr)
    clf = RandomForestClassifier(
        n_estimators=80, class_weight="balanced_subsample", random_state=42, n_jobs=1
    )
    clf.fit(scaler.transform(X_tr), y_tr)
    return scaler, clf, source_label


if mode == "AI4I 2020 Tabular (SYNTHETIC)":
    st.info(
        "SYNTHETIC TABULAR TASK (UCI AI4I 2020) — Independent binary failure-risk screen. "
        "No fabricated temporal sequences. Never pooled with UCI Hydraulic 447."
    )
    scaler, clf, src_lbl = _load_ai4i_demo_model()
    st.caption(f"Interactive model source: `{src_lbl}` (excludes UDI, Product ID, Machine failure, TWF/HDF/PWF/OSF/RNF).")

    c1, c2, c3 = st.columns(3)
    prod_type = c1.selectbox("Product Type", options=["L", "M", "H"], index=0)
    air_t = c1.number_input("Air temperature [K]", min_value=290.0, max_value=315.0, value=300.0, step=0.5)
    proc_t = c2.number_input("Process temperature [K]", min_value=300.0, max_value=325.0, value=310.0, step=0.5)
    rpm = c2.number_input("Rotational speed [rpm]", min_value=1100.0, max_value=3000.0, value=1500.0, step=25.0)
    torque = c3.number_input("Torque [Nm]", min_value=3.0, max_value=80.0, value=40.0, step=1.0)
    wear = c3.number_input("Tool wear [min]", min_value=0.0, max_value=260.0, value=100.0, step=5.0)

    type_code = {"L": 0.0, "M": 1.0, "H": 2.0}[prod_type]
    x_row = np.array([[type_code, air_t, proc_t, rpm, torque, wear]], dtype=np.float32)
    p_fail = float(clf.predict_proba(scaler.transform(x_row))[0, 1])
    advisory = "WATCH / INSPECT (ADVISORY)" if p_fail >= 0.4 else ("UNCERTAIN" if p_fail >= 0.2 else "NOMINAL (ADVISORY)")
    m1, m2 = st.columns(2)
    m1.metric("Estimated Failure Probability", f"{p_fail:.3f}")
    m2.metric("Advisory State", advisory)
    st.caption("Operator advisory only — no automatic maintenance or machine command.")

    ai_sum = Path("artifacts/runs/stage4_ai4i/ai4i_summary.json")
    if ai_sum.is_file():
        st.subheader("Held-Out Benchmark Summary (Synthetic AI4I 2020)")
        ad = json.loads(ai_sum.read_text(encoding="utf-8"))
        rows = [
            {
                "model": k,
                "pr_auc": round(float(v["pr_auc"]), 4),
                "f1": round(float(v["f1"]), 4),
                "recall": round(float(v["recall"]), 4),
                "false_alarms": v["false_alarms"],
            }
            for k, v in ad["models"].items()
        ]
        st.dataframe(pd.DataFrame(rows), use_container_width=True)

elif mode == "NASA C-MAPSS RUL (SIMULATED)":
    st.info(
        "SIMULATED TRAJECTORY RUL (NASA C-MAPSS FD001–FD004) — Split strictly by engine ID. "
        "NEVER conflate with hydraulic health or claim field-fleet validation."
    )
    cm_path = Path("artifacts/runs/stage4_cmapss/cmapss_summary.json")
    if not cm_path.is_file():
        st.error("C-MAPSS summary not found. Run `scripts/run_v12_and_cmapss.py --task cmapss` first.")
    else:
        cm = json.loads(cm_path.read_text(encoding="utf-8"))
        st.caption(cm["provenance_note"])
        rows = []
        for sub, sd in sorted(cm["subsets"].items()):
            for mname, md in sd["models"].items():
                uf = md["unit_final"]
                rows.append(
                    {
                        "subset": sub,
                        "n_test_engines": sd["n_test_engines"],
                        "model": mname,
                        "unit_rmse": round(uf["rmse"], 2),
                        "unit_mae": round(uf["mae"], 2),
                        "phm08_score": round(uf["phm08_score"], 1),
                        "conformal_cov": round(uf["conformal_coverage"], 3),
                        "conformal_width": round(uf["conformal_width"], 1),
                    }
                )
        st.dataframe(pd.DataFrame(rows), use_container_width=True)

elif mode == "CWRU 12 kHz Bearing (Cross-Domain)":
    st.info(
        "OFFICIAL CWRU 12 kHz DRIVE-END BEARING CORPUS (real_lab_rig) — Separate bearing fault taxonomy "
        "(normal, inner_race, ball, outer_race). Split strictly load-disjoint (0→1→2→3 HP). Never coerced to hydraulic classes."
    )
    cw_path = Path("artifacts/runs/stage7_cwru_transfer/cwru_transfer_summary.json")
    if not cw_path.is_file():
        st.error("CWRU summary not found. Run `scripts/run_cwru_and_transfer.py` first.")
    else:
        cw = json.loads(cw_path.read_text(encoding="utf-8"))
        col1, col2, col3 = st.columns(3)
        col1.metric("No-Transfer F1 (3 seeds)", f"{cw['no_transfer_summary']['macro_f1_mean']:.4f}")
        col2.metric("HYD→CWRU Transfer F1", f"{cw['hydraulic_transfer_summary']['macro_f1_mean']:.4f}")
        col3.metric("Delta", f"{cw['transfer_delta_macro_f1']:+.4f}")
        st.caption(cw["caveat"])

elif mode == "Upload JSON Cycle":
    uploaded = st.file_uploader("Upload SensorCycle JSON (input-only, no labels)", type=["json"])
    if uploaded is not None:
        payload = json.loads(uploaded.read().decode("utf-8"))
        st.subheader("Uploaded Cycle Summary")
        st.json({k: v for k, v in payload.items() if k != "channels"})
        channels = payload.get("channels", {})
        if channels:
            sel_ch = st.selectbox("Select sensor channel", options=list(channels.keys()))
            st.line_chart(pd.DataFrame({sel_ch: channels[sel_ch]}))
        st.info("Connect FastAPI endpoint (/v1/diagnose) to score live uploaded JSON cycles.")

else:
    if mode == "Synthetic Fixture Demo":
        st.info("DEMO / SYNTHETIC FIXTURE DATA — Metrics below do NOT reflect real-world performance.")
        pred_candidates = [
            Path("artifacts/runs/nb_n02_smoke/predictions/logistic_regression_test_seed42.jsonl"),
        ]
        audit_path = Path("artifacts/runs/nb_n02_smoke/data_audit.json")
    else:
        st.caption("Source: Experimental UCI Hydraulic Systems test rig (dataset 447 — not a field fleet).")
        pred_candidates = [
            Path("artifacts/runs/stage2_uci447_seed42/predictions/cnn1d_test_seed42.jsonl"),
            Path("artifacts/runs/stage2_uci447_seed42/predictions/gru_test_seed42.jsonl"),
            Path("artifacts/runs/stage1_uci447_seed42/predictions/logistic_regression_test_seed42.jsonl"),
        ]
        audit_path = Path("artifacts/runs/stage1_uci447_seed42/data_audit.json")

    pred_path = next((p for p in pred_candidates if p.is_file()), None)
    if pred_path is None:
        st.error(
            "No prediction artifact found for selected mode. Run `scripts/run_stage1.py` or "
            "`scripts/run_stage2.py` first."
        )
    else:
        rows = [
            json.loads(line)
            for line in pred_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        st.caption(f"Loaded `{len(rows)}` held-out predictions from `{pred_path}`.")

        col1, col2, col3 = st.columns(3)
        n_abstain = sum(1 for r in rows if bool(r.get("abstain", False)))
        n_exact = sum(
            1
            for r in rows
            if (not bool(r.get("abstain", False)))
            and all(str(r["y_pred"][c]) == str(r["y_true"][c]) for c in HYDRAULIC_COMPONENTS)
        )
        col1.metric("Cycles Shown", len(rows))
        col2.metric("Abstained (UNKNOWN)", n_abstain)
        col3.metric("Exact Multi-Comp Match", f"{(100.0 * n_exact / max(1, len(rows))):.1f}%")

        sample_ids = [r["sample_id"] for r in rows]
        selected_id = st.selectbox("Inspect cycle (sample_id)", options=sample_ids, index=0)
        rec = next(r for r in rows if r["sample_id"] == selected_id)

        st.subheader(f"Component Diagnosis — `{selected_id}` (Group: `{rec.get('group_id')}`)")
        if rec.get("abstain", False):
            st.error(f"ABSTAINED (UNKNOWN) — Reason codes: {', '.join(rec.get('reason_codes', []))}")

        comp_cols = st.columns(len(HYDRAULIC_COMPONENTS))
        for idx, comp in enumerate(HYDRAULIC_COMPONENTS):
            with comp_cols[idx]:
                probs = rec["probabilities"][comp]
                yp = "UNKNOWN" if rec.get("abstain", False) else str(rec["y_pred"][comp])
                yt = str(rec["y_true"][comp])
                conf = max(probs.values())
                sem = HYDRAULIC_CLASS_SEMANTICS.get(comp, {}).get(yp, yp)
                st.metric(
                    label=comp.replace("_", " ").title(),
                    value=yp,
                    delta=f"Conf {conf:.2f} | True {yt}",
                )
                st.caption(sem)
                prob_df = pd.DataFrame(
                    {"class": list(probs.keys()), "probability": list(probs.values())}
                ).set_index("class")
                st.bar_chart(prob_df)

        st.subheader("Alarm / Abstention History (Selected Slice)")
        hist_rows = [
            {
                "sample_id": r["sample_id"],
                "group_id": r.get("group_id"),
                "abstain": bool(r.get("abstain", False)),
                "min_conf": round(
                    min(max(r["probabilities"][c].values()) for c in HYDRAULIC_COMPONENTS), 3
                ),
                "reasons": ", ".join(r.get("reason_codes", [])),
                "model": r.get("model"),
                "seed": r.get("seed"),
            }
            for r in rows[:100]
        ]
        st.dataframe(pd.DataFrame(hist_rows), use_container_width=True)

    if audit_path.is_file():
        with st.expander("Sensor Channel Audit Summary (17 channels)"):
            audit = json.loads(audit_path.read_text(encoding="utf-8"))
            ch_rows = [
                {
                    "channel": ch,
                    "rate_hz": audit["channel_stats"][ch]["sampling_rate_hz"],
                    "unit": audit["channel_stats"][ch]["unit"],
                    "missing_%": round(100.0 * audit["channel_stats"][ch]["missing_fraction"], 2),
                    "mean": round(float(audit["channel_stats"][ch]["mean"] or 0.0), 3),
                    "std": round(float(audit["channel_stats"][ch]["std"] or 0.0), 3),
                    "lag1_r": round(float(audit["channel_stats"][ch]["lag1_cycle_mean_autocorr"] or 0.0), 4),
                }
                for ch in HYDRAULIC_CHANNEL_ORDER
            ]
            st.dataframe(pd.DataFrame(ch_rows), use_container_width=True)
