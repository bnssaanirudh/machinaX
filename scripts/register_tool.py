"""Initialize, update, validate, and render docs/task_register.json and docs/TASK_REGISTER.md."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
REGISTER_JSON = ROOT / "docs" / "task_register.json"
REGISTER_MD = ROOT / "docs" / "TASK_REGISTER.md"

VALID_STATUSES = {"TODO", "IN_PROGRESS", "DONE", "PARTIAL", "BLOCKED", "NOT_APPLICABLE"}

# (id, title, stage, dependencies, priority)
TICKETS: list[tuple[str, str, str, list[str], str]] = [
    # Stage I — foundation, data, leakage controls (C01-C10)
    ("C01", "Repository bootstrap: pyproject, provisional license, README, src-layout, Ruff, pytest", "I", [], "P0"),
    ("C02", "Config and manifest schemas with typed validation and deterministic digest", "I", ["C01"], "P0"),
    ("C03", "UCI hydraulic downloader: idempotent fetch, SHA256, safe extraction, offline fixture", "I", ["C02"], "P0"),
    ("C04", "Hydraulic parser: native-rate sensor files, profile targets, cycle alignment, masks", "I", ["C03"], "P0"),
    ("C05", "Exploratory audit: distributions, rates, class counts, correlations, stability, duplicates", "I", ["C04"], "P0"),
    ("C06", "Deterministic split registry: blocked/grouped splits, guard gaps, disjointness assertions", "I", ["C04"], "P0"),
    ("C07", "Feature/preprocess pipeline: train-only scaling, stats, slope, RMS, missing indicators", "I", ["C06"], "P0"),
    ("C08", "Classical baselines: majority, logistic regression, random forest, gradient boosting", "I", ["C07"], "P0"),
    ("C09", "Dataset quality tests: corrupt files, unsafe zip paths, invalid timestamps, leakage", "I", ["C04", "C06", "C07"], "P0"),
    ("C10", "Stage I gate: N01/N02 reproducible CPU run, saved manifests and baseline predictions", "I", ["C05", "C08", "C09"], "P0"),
    # Stage II — first deep-learning MVP (C11-C20)
    ("C11", "Tensor adapter: native-rate tensors or anti-aliased resampling, masks, deterministic loaders", "II", ["C06", "C07"], "P0"),
    ("C12", "Compact 1D-CNN baseline: temporal conv, pooling, independent component heads", "II", ["C11"], "P0"),
    ("C13", "GRU or TCN comparator: modest size, matched budget, latency measurements", "II", ["C11"], "P0"),
    ("C14", "Multi-task loss and class map: legal severity mappings, label masks, per-head logging", "II", ["C11"], "P0"),
    ("C15", "Trainer: seeded training, val macro-F1 early stopping, checkpoint/restart, best export", "II", ["C12", "C14"], "P0"),
    ("C16", "Evaluator: macro-F1, balanced acc, P/R, confusion matrix, exact multi-comp acc, PR-AUC", "II", ["C15"], "P0"),
    ("C17", "Error analysis: stratify by severity, condition group, stability status with support", "II", ["C16"], "P0"),
    ("C18", "Basic REST endpoint: /health, /v1/models, /v1/diagnose with model hash and flags", "II", ["C15"], "P0"),
    ("C19", "Streamlit local dashboard: replay/upload demo, traces, diagnosis, abstention state", "II", ["C18"], "P0"),
    ("C20", "MVP gate (G2): clean replay, physical-data model run, baselines, API, demo", "II", ["C13", "C16", "C17", "C18", "C19"], "P0"),
    # Stage III — trustworthy diagnostic research (C21-C32)
    ("C21", "Independent calibration: calibration-only temperature scaling, reliability, ECE, NLL, Brier", "III", ["C16"], "P0"),
    ("C22", "Quality metrics: missingness, clipping, flatlines, timestamp jitter, saturation, range", "III", ["C07"], "P0"),
    ("C23", "Quality-conditioned fusion: per-sensor encoders, mask-aware gating, all-missing abstains", "III", ["C11", "C22"], "P0"),
    ("C24", "Fusion comparators: concat, equal pool, mask-only, quality-gated under matched budget", "III", ["C23"], "P0"),
    ("C25", "Selective diagnostics: confidence/quality gate, UNKNOWN, risk-coverage and AURC", "III", ["C21", "C22"], "P0"),
    ("C26", "Conformal prediction option: component split conformal sets on disjoint calibration", "III", ["C21"], "P0"),
    ("C27", "Sensor corruption suite: deterministic drop, noise, clip, drift, timestamp faults", "III", ["C22"], "P0"),
    ("C28", "Operating-condition evaluation: held-out blocks/conditions, covariate shift vs unseen", "III", ["C25", "C27"], "P0"),
    ("C29", "Evidence attribution: per-sensor occlusion, faithfulness ablation, perturbation consistency", "III", ["C23", "C25"], "P0"),
    ("C30", "Unified decision record: digest-bound canonical serialization and tamper tests", "III", ["C21", "C25", "C29"], "P0"),
    ("C31", "Controlled ablation: remove quality gate, calibration, masks, multi-task individually", "III", ["C24", "C25", "C27"], "P0"),
    ("C32", "Research gate (G3): frozen protocol, 3+ seeds, per-sample evidence, negative findings", "III", ["C26", "C28", "C30", "C31"], "P0"),
    # Stage IV — optional AI4I and prognostics (C33-C42)
    ("C33", "AI4I downloader/schema: synthetic designation and fault-flag leakage tests", "IV", ["C02"], "P2"),
    ("C34", "AI4I baselines: calibrated logistic, RF/GBM, small MLP with PR-AUC/recall/false alarms", "IV", ["C33"], "P2"),
    ("C35", "AI4I adapter and UI mode: independent task, no artificial sequences or pooled scores", "IV", ["C34", "C19"], "P2"),
    ("C36", "NASA C-MAPSS availability audit and parser: provenance, terms, engine IDs/sensors", "IV", ["C02"], "P2"),
    ("C37", "Engine-level splits: train-only scaling, non-crossing windows, train/test RUL labels", "IV", ["C36"], "P2"),
    ("C38", "RUL baselines: mean/median, regression, optional LSTM/TCN; uncapped evaluation", "IV", ["C37"], "P2"),
    ("C39", "RUL uncertainty: quantile/conformal intervals, MAE/RMSE/coverage/width by engine", "IV", ["C38"], "P2"),
    ("C40", "RUL evaluation: per-unit final and per-cycle separately, verified score formula", "IV", ["C38", "C39"], "P2"),
    ("C41", "Replay for RUL: chronological causal windows, simulated provenance, no actuation", "IV", ["C40"], "P2"),
    ("C42", "Extension gate (G4): per-source report, blocked unavailable assets explicitly marked", "IV", ["C35", "C41"], "P2"),
    # Stage V — deployable demonstration (C43-C52)
    ("C43", "Persistent SQLite audit: transactional inserts, migrations, uniqueness, crash recovery", "V", ["C30"], "P1"),
    ("C44", "Replay service: time-ordered, configurable speed, deterministic, late/dup/missing handling", "V", ["C43"], "P1"),
    ("C45", "Model registry: immutable bundles, checksums, hash checks, rollback, corrupt rejection", "V", ["C30"], "P1"),
    ("C46", "API security: size limits, schema/range checks, auth profile, local-only mode, rate limit", "V", ["C18", "C45"], "P1"),
    ("C47", "Operational dashboard: fleet demo, severity, uncertainty, quality, alarms, accessibility", "V", ["C19", "C44", "C46"], "P1"),
    ("C48", "Alert policy: persistence/debounce/hysteresis, false-alert rate, ack, no actuation", "V", ["C43", "C44"], "P1"),
    ("C49", "Deployment: Dockerfile, compose healthchecks calling API, pinned deps, non-root user", "V", ["C46", "C47"], "P1"),
    ("C50", "Edge benchmark: CPU batch-1 p50/p95/p99, throughput, RSS, size, warmup, hardware", "V", ["C45"], "P1"),
    ("C51", "Observability: structured logs, latency, quality, drift indicator, alert counts, redaction", "V", ["C46", "C48"], "P1"),
    ("C52", "Reliability gate (G5): malformed input, missing sensor, corrupt bundle, rollback, replay", "V", ["C49", "C50", "C51"], "P1"),
    # Stage VI — reproducibility, research and release (C53-C60)
    ("C53", "Formal experimental protocol: RQs, budgets, split hashes, metrics, aggregation, CIs", "VI", ["C32"], "P0"),
    ("C54", "Benchmark matrix: 3+ seeds, matched resources, paired block bootstrap, full tables", "VI", ["C53"], "P0"),
    ("C55", "Independent evidence audit: recompute metrics from predictions, verify hashes/counts", "VI", ["C54"], "P0"),
    ("C56", "Notebook execution: N01-N10 runnable smoke/full wrappers preserving full evidence", "VI", ["C55"], "P1"),
    ("C57", "Technical report and model cards: dataset type, failures, shifts, rejects, risks, limits", "VI", ["C55"], "P0"),
    ("C58", "Literature/prior-art review: closest methods, distinctions, confidential IP note", "VI", ["C53"], "P1"),
    ("C59", "Release CI: lint, types, tests, dep audit, container/evidence checks, verified status", "VI", ["C52", "C55"], "P0"),
    ("C60", "First-release acceptance (G6): checklist, diagram, demo, runbook, matrix, backlog, limits", "VI", ["C56", "C57", "C58", "C59"], "P0"),
    # Stage VII — external validation and deeper representations (C61-C70)
    ("C61", "Independent measured machinery dataset adapter: verify source, license, group split", "VII", ["C02", "C06"], "P2"),
    ("C62", "Multirate encoder comparison: per-rate stems, antialias resampling, masked pooling", "VII", ["C11", "C24"], "P1"),
    ("C63", "Compact self-supervised pretraining: train-only masked/contrastive, linear vs finetune", "VII", ["C11", "C15"], "P1"),
    ("C64", "Label-efficiency protocol: frozen group-level fractions (10/25/50/100%), fixed seeds", "VII", ["C63"], "P1"),
    ("C65", "Cross-domain representation study: task-specific heads, target-train-only calibration", "VII", ["C61", "C63"], "P2"),
    ("C66", "Sensor-graph hypothesis: topology/heuristic adjacency, mask-aware message passing", "VII", ["C23"], "P1"),
    ("C67", "Context-conditioned reliability: decision-time context, learned reliability head", "VII", ["C23", "C27"], "P1"),
    ("C68", "Temporal consistency research: no memory vs causal EMA vs recurrent state, run resets", "VII", ["C13", "C06"], "P1"),
    ("C69", "Representation and robustness audit: domain/group probes, matched ablations, overhead", "VII", ["C62", "C63", "C66", "C67"], "P1"),
    ("C70", "Research-extension gate (G7): replication/blocked record, frozen protocol, claims", "VII", ["C64", "C65", "C68", "C69"], "P1"),
    # Stage VIII — calibrated decisions, drift and fault resilience (C71-C80)
    ("C71", "Formal selective-risk policy: per-head/joint estimands, frozen thresholds, sensitivity", "VIII", ["C25"], "P1"),
    ("C72", "Group-aware uncertainty qualification: empirical group-wise calibration/coverage limits", "VIII", ["C26", "C71"], "P1"),
    ("C73", "Shift detector evaluation: training-reference checks, val/cal thresholds, delay/power", "VIII", ["C27", "C28"], "P1"),
    ("C74", "Drift-aware advisory state machine: NORMAL/WATCH/DEGRADED/UNKNOWN/RECOVERY", "VIII", ["C73", "C22"], "P1"),
    ("C75", "Correlated and compound sensor failure suite: multi-drop, bias, stuck, burst, jitter", "VIII", ["C27"], "P1"),
    ("C76", "Adversarial data-contract tests: oversized, NaN/Inf, time order, units, valid masks", "VIII", ["C09", "C46"], "P1"),
    ("C77", "Sequential advisory policy: pointwise vs persistence/hysteresis on ordered cycles", "VIII", ["C48", "C74"], "P1"),
    ("C78", "Outcome-feedback pipeline: reviewed/confirmed/rejected records separated from evidence", "VIII", ["C43", "C30"], "P1"),
    ("C79", "Failure-mode red-team matrix: missing model, stale cal, skew, corrupt manifest, spikes", "VIII", ["C74", "C75", "C76"], "P1"),
    ("C80", "Decision reliability gate (G8): fault replay invariants, coverage, remaining hazards", "VIII", ["C72", "C77", "C78", "C79"], "P1"),
    # Stage IX — field integration, edge and secure operations (C81-C90)
    ("C81", "Hardware-agnostic sensor gateway: read-only interface, clock, sequence, CSV/JSON replay", "IX", ["C44"], "P1"),
    ("C82", "Optional industrial read-only adapter: isolated MQTT/OPC-UA path if authorized", "IX", ["C81"], "P2"),
    ("C83", "Bounded streaming windows: per-asset ring buffers, late/dup/reorder, backpressure", "IX", ["C81"], "P1"),
    ("C84", "Transactional idempotent event pipeline: unique keys, atomic audit/outbox, crash tests", "IX", ["C43", "C83"], "P1"),
    ("C85", "Edge artifact export: ONNX/TorchScript parity under masks and abstention agreement", "IX", ["C45", "C50"], "P2"),
    ("C86", "Quantization/optimization: FP32 vs reduced precision on train-only cal inputs", "IX", ["C85"], "P2"),
    ("C87", "Device qualification: target CPU/edge p50/p95/p99, RSS, sustained stream or blocked", "IX", ["C50", "C85"], "P2"),
    ("C88", "Access control and audit integrity: viewer/operator/admin RBAC, hash chain, rotation", "IX", ["C46", "C43"], "P1"),
    ("C89", "Deployment hardening: readiness, backup/restore, rollback, graceful shutdown, scan", "IX", ["C49", "C88"], "P1"),
    ("C90", "Operational qualification gate (G9): local vs sim vs device vs site separation", "IX", ["C82", "C84", "C86", "C87", "C89"], "P1"),
    # Stage X — scientific audit, innovation/IP package, final handoff (C91-C100)
    ("C91", "Preregister advanced experiments: protocol ID/hash, hypotheses, budgets, stop criteria", "X", ["C70", "C80"], "P1"),
    ("C92", "Execute benchmark matrix: multi-seed feasible baselines + proposed, keep failed runs", "X", ["C91"], "P1"),
    ("C93", "Ablation and negative controls: shuffled mask/label diagnostic-only leakage controls", "X", ["C92"], "P1"),
    ("C94", "Independent evaluator: separate metric recomputation, denominators, tamper detection", "X", ["C92", "C55"], "P1"),
    ("C95", "Statistical and limitations audit: unit-count CIs, multi-comparison, honest claims table", "X", ["C93", "C94"], "P1"),
    ("C96", "Notebook/reproducibility completion: N01-N16 smoke/full links and replay checks", "X", ["C94"], "P1"),
    ("C97", "Literature and prior-art map: verified papers/patents, distinctions, open questions", "X", ["C58", "C95"], "P1"),
    ("C98", "Invention/evidence dossier: private mechanism specs, pseudocode, tradeoffs, boundaries", "X", ["C95", "C97"], "P1"),
    ("C99", "Final release candidate: locked deps, verifiable bundle, CI, docs, rollback, changelog", "X", ["C96", "C98", "C90"], "P1"),
    ("C100", "Final independent acceptance (G10): per-ticket audit, recomputation, explicit status", "X", ["C99"], "P1"),
]

GATES = [
    ("G1", "C01–C10", "Deterministic provenance, leakage-safe split and verified baseline"),
    ("G2", "C11–C20", "Real-data core model, honest baseline comparison, API/UI, local smoke"),
    ("G3", "C21–C32", "Calibrated selective diagnosis, corruption evaluation and matched ablations"),
    ("G4", "C33–C42", "Optional AI4I and simulated RUL verified separately; unavailable blocked"),
    ("G5", "C43–C52", "Local demonstration, transactional audit, rollback and runtime tests"),
    ("G6", "C53–C60", "First-release evidence recomputation and release-readiness audit (MVP gate)"),
    ("G7", "C61–C70", "External measured-data candidate or blocked; deeper research evidence"),
    ("G8", "C71–C80", "Decision reliability and adversarial/fault/shift robustness"),
    ("G9", "C81–C90", "Verified replay/integration profile, device qualification if authorized"),
    ("G10", "C91–C100", "Confirmatory evidence, independent audit, private IP dossier, handoff"),
    ("G11", "C101–C110", "Official C-MAPSS SHA-256, live TCP MQTT/OPC-UA, v2 envelope, gateway, hw qual & soak"),
    ("G12", "C111–C120", "Additional bearing corpora, XGBoost/InceptionTime/Transformer/SSL, adaptive fusion, early warning"),
    ("G13", "C121–C130", "React 18/TS/Vite fleet dashboard (8 views) verified in headless Chrome E2E"),
    ("G14", "C131–C140", "PostgreSQL/TimescaleDB migrations, outbox DLQ, multi-tenant JWT/RBAC, Prometheus, Bandit & SBOM"),
    ("G15", "C141–C150", "ONNX Runtime, offline edge agent, digital twin, simulator, CMMS, governance & final audit"),
    ("G16", "C151–C160", "Unified v1/v2 inference, telemetry pipeline, live React console, C156 EW fix & 15-step golden path"),
    ("G17", "C161–C170", "Advanced Reliability Lab: persistent revocation/governance, fault-injection lab, drift, shadow parity, feedback & UI"),
    ("G18", "C171–C180", "Phase XVIII v0.5: reliability policy, champion-challenger routing, C173 2nd-cycle EW, 60s windowing, backend twin, SVG topology, counterfactual lab, advisory & incidents"),
    ("G19", "C181–C200", "Phase XIX v1.0.0-rc1: benchmarks, sharded dispatcher, resilience suite, observability, selective risk study, security hardening, DB indexes, OpenAPI, CI Playwright E2E, portfolio & SLAY HACKS docs"),
    ("G20", "C201–C210", "Phase XX v1.0.0-rc2: remote CI audit, zero-pickle XGB/ensemble bundles, atomic promote/rollback, 5-fold blocked CV, 2-process WAL consistency, 6.2x HTTP replay speedup, slim API Dockerfile & SLAY HACKS eligibility audit"),
    ("G21", "C211–C220", "Phase XXI v1.0.0-rc3: Fold 2 selective-risk study, shared CAS model registry + global-admin RBAC, durable asset leases (PG 007), bounded LRU cache + inplace_predict RSS fix, slim Compose zero-pillow deployment, resumable soak runner & full doc sync"),
    ("G22", "C221–C228", "Phase XXII v1.0.0-rc4 release freeze: per-inference cross-replica registry sync + fail-closed generation provenance, PG 008 lease fencing tokens, complete vs component-wise selective risk eval, legacy governance/audit RBAC closure, matched benchmark, operational honesty & portfolio quickstart"),
]


def build_initial_register() -> dict[str, Any]:
    return {
        "project": "MachinaSense-X",
        "schema_version": "1.0.0",
        "baseline_plan_file": "MachinaSense-X_Master_Implementation_Plan.md",
        "baseline_audit_file": "docs/BASELINE_AUDIT.md",
        "total_tickets": len(TICKETS),
        "tasks": [
            {
                "id": tid,
                "title": title,
                "stage": stage,
                "dependencies": deps,
                "priority": priority,
                "status": "TODO",
                "files": [],
                "checks": [],
                "evidence": [],
                "limitations": [],
                "commit": "",
            }
            for tid, title, stage, deps, priority in TICKETS
        ],
    }


def render_markdown(data: dict[str, Any]) -> str:
    tasks = data["tasks"]
    counts = Counter(t["status"] for t in tasks)
    lines = [
        f"# MachinaSense-X Task Register (C01–C{len(tasks):02d})",
        "",
        "Generated from [task_register.json](task_register.json) via `scripts/register_tool.py render`.",
        "Original 60-ticket IDs (C01–C60) from `MachinaSense-X_Master_Implementation_Plan.md` and C61–C100 are preserved verbatim without renumbering; C101–C150 extend the platform through Phases XI–XV.",
        "",
        "## Status Summary",
        "",
        "| Status | Count |",
        "|---|---:|",
    ]
    for status in ("DONE", "PARTIAL", "BLOCKED", "IN_PROGRESS", "TODO", "NOT_APPLICABLE"):
        lines.append(f"| {status} | {counts.get(status, 0)} |")
    lines.append(f"| **TOTAL** | **{len(tasks)}** |")
    lines.extend(["", "## Gates", "", "| Gate | Tickets | Key Condition |", "|---|---|---|"])
    for gid, span, cond in GATES:
        lines.append(f"| {gid} | {span} | {cond} |")
    lines.extend(
        [
            "",
            f"## Full {len(tasks)}-Ticket Register",
            "",
            "| ID | Stage | Priority | Status | Deps | Title | Files | Checks / Evidence | Limitations | Commit |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
    )
    for t in tasks:
        deps = ", ".join(t["dependencies"]) if t["dependencies"] else "-"
        files = ", ".join(f"`{f}`" for f in t["files"]) if t["files"] else "-"
        ev_parts = list(t["checks"]) + list(t["evidence"])
        ev = "; ".join(ev_parts) if ev_parts else "-"
        lims = "; ".join(t["limitations"]) if t["limitations"] else "-"
        commit = f"`{t['commit']}`" if t["commit"] else "-"
        lines.append(
            f"| {t['id']} | {t['stage']} | {t['priority']} | **{t['status']}** | {deps} | {t['title']} | {files} | {ev} | {lims} | {commit} |"
        )
    lines.append("")
    return "\n".join(lines)


def validate_register(data: dict[str, Any]) -> None:
    tasks = data.get("tasks", [])
    ids = [t["id"] for t in tasks]
    if len(ids) not in (100, 150, 160, 170, 180, 200, 210, 220, 228):
        raise ValueError(f"Expected 100, 150, 160, 170, 180, 200, 210, 220, or 228 tickets, got {len(ids)}")
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate ticket IDs")
    id_set = set(ids)
    for t in tasks:
        if t["status"] not in VALID_STATUSES:
            raise ValueError(f"Invalid status '{t['status']}' on {t['id']}")
        for dep in t["dependencies"]:
            if dep not in id_set:
                raise ValueError(f"Unknown dependency '{dep}' on {t['id']}")


def update_tickets(data: dict[str, Any], updates_path: Path) -> None:
    updates = json.loads(updates_path.read_text(encoding="utf-8"))
    by_id = {t["id"]: t for t in data["tasks"]}
    for tid, patch in updates.items():
        if tid not in by_id:
            raise KeyError(f"Unknown ticket ID: {tid}")
        task = by_id[tid]
        for field in ("status", "files", "checks", "evidence", "limitations", "commit"):
            if field in patch:
                task[field] = patch[field]


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    sub.add_parser("render")
    sub.add_parser("validate")
    up = sub.add_parser("update")
    up.add_argument("updates_json", type=Path)
    args = parser.parse_args()

    if args.cmd == "init":
        data = build_initial_register()
        validate_register(data)
        REGISTER_JSON.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        REGISTER_MD.write_text(render_markdown(data), encoding="utf-8")
        print("Initialized 100-ticket register.")
    elif args.cmd == "render":
        data = json.loads(REGISTER_JSON.read_text(encoding="utf-8"))
        validate_register(data)
        REGISTER_MD.write_text(render_markdown(data), encoding="utf-8")
        print("Rendered TASK_REGISTER.md.")
    elif args.cmd == "validate":
        data = json.loads(REGISTER_JSON.read_text(encoding="utf-8"))
        validate_register(data)
        print(f"Register valid: {len(data['tasks'])} tickets.")
    elif args.cmd == "update":
        data = json.loads(REGISTER_JSON.read_text(encoding="utf-8"))
        update_tickets(data, args.updates_json)
        validate_register(data)
        REGISTER_JSON.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        REGISTER_MD.write_text(render_markdown(data), encoding="utf-8")
        print(f"Updated register from {args.updates_json}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
