"""Thin authenticated FastAPI router for the Incident Command Center (/v2/command-center/*).

Strictly reuses JWTAuthService, PlatformRepository / PostgresPlatformRepository,
DiagnosticService, TelemetryInferencePipeline, and apply_fault_injection.
"""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

import numpy as np
from fastapi import APIRouter, Header, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field

from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER
from machinasense.reliability.fault_lab import FaultInjectionSpec, apply_fault_injection
from machinasense.serving.auth import ROLE_RANK, AuthClaims, JWTAuthService
from machinasense.serving.diagnostic_service import DiagnosticService
from machinasense.serving.incident_command import (
    SCENARIO_BY_ID,
    SCENARIO_CATALOG,
    answer_incident_question,
    compute_forced_vs_selective,
    compute_report_digest,
    load_research_explorer_data,
    render_incident_report_html,
    sanitize_filename,
)
from machinasense.serving.pipeline import TelemetryInferencePipeline, load_recorded_hydraulic_cycle

ScenarioId = Literal["baseline_clean", "sensor_dropout_6ch", "all_sensors_missing", "gradual_drift_noise"]


class CreateSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asset_id: str = Field(default="hyd_rig_01", min_length=1, max_length=128)
    title: str = Field(default="Guided Incident Drill", min_length=3, max_length=160)


class RunScenarioRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario_id: ScenarioId
    cycle_index: int = Field(default=0, ge=0, le=500)
    seed: int = Field(default=42, ge=0, le=1_000_000)
    severity: float | None = Field(default=None, ge=0.0, le=1.0)


class AskAssistantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=2, max_length=500)


def build_command_center_router(
    *,
    repo: Any,
    auth: JWTAuthService,
    diagnostic_service: DiagnosticService,
    pipeline: TelemetryInferencePipeline,
    demo_mutations_enabled: bool = False,
) -> APIRouter:
    router = APIRouter(prefix="/v2/command-center", tags=["command-center"])

    def _require(authorization: str | None, min_role: str) -> AuthClaims:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing Bearer JWT")
        token = authorization.split(" ", 1)[1].strip()
        try:
            claims = auth.verify_token(token)
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=f"Invalid token: {exc}") from exc
        if ROLE_RANK.get(claims.role, 0) < ROLE_RANK.get(min_role, 99):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Requires role >= {min_role}")
        return claims

    def _require_demo_mutation(claims: AuthClaims, asset_id: str) -> None:
        # Scenario inference persists diagnostics, updates asset status and can
        # create advisory alerts. Never route it to production/operational assets.
        if not demo_mutations_enabled or (claims.tenant_id, asset_id) != ("demo_org", "hyd_rig_01"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Scenario changes are restricted to the seeded local SQLite demo rig (demo_org/hyd_rig_01).",
            )

    def _get_session_or_404(claims: AuthClaims, session_id: str) -> dict[str, Any]:
        sess = repo.get_demo_session(claims.tenant_id, session_id)
        if sess is None:
            raise HTTPException(status_code=404, detail="Command-center session not found in tenant scope")
        return sess

    def _build_report_bundle(claims: AuthClaims, session_id: str) -> dict[str, Any]:
        sess = _get_session_or_404(claims, session_id)
        runs = repo.list_demo_session_runs(claims.tenant_id, session_id)
        latest = runs[-1] if runs else None
        diag = repo.get_diagnostic(claims.tenant_id, latest["diagnostic_id"]) if (latest and latest.get("diagnostic_id")) else None
        rec = diag["record"] if diag else None
        attr = diag["attribution"] if diag else None
        comp = (
            compute_forced_vs_selective(rec)
            if rec
            else {
                "computable": False,
                "not_computable_reason": "NO_RUN_YET",
                "same_input_digest": "",
                "model_id": "",
                "registry_generation": None,
                "valid_fraction": 0.0,
                "selective_abstain": False,
                "selective_labels": {},
                "selective_reason_codes": [],
                "forced_labels": {},
                "disagreement_components": [],
                "forced_note": "No scenario run executed yet for this session.",
                "disclaimer": "Demo analytical comparator only — NOT an alternate production policy.",
            }
        )

        timeline: list[dict[str, Any]] = [
            {
                "event_id": f"sess_created_{sess['session_id']}",
                "timestamp": datetime.fromtimestamp(float(sess["created_at"]), tz=UTC).isoformat(),
                "event_type": "SESSION_CREATED",
                "status": "COMPLETE",
                "detail": f"Created isolated session '{sess['title']}' for {sess['asset_id']}",
            }
        ]
        for r in runs:
            ts = datetime.fromtimestamp(float(r["created_at"]), tz=UTC).isoformat()
            timeline.append(
                {
                    "event_id": f"run_{r['run_id']}",
                    "timestamp": ts,
                    "event_type": f"SCENARIO_{r['scenario_id'].upper()}",
                    "status": "COMPLETE",
                    "detail": f"model={r.get('model_id')} gen={r.get('registry_generation')} diag={r.get('diagnostic_id')} digest={str(r.get('record_digest') or '')[:16]}",
                }
            )
            if r.get("alert_id"):
                hist = repo.list_alert_history(claims.tenant_id, str(r["alert_id"]))
                for h in hist:
                    timeline.append(
                        {
                            "event_id": f"aud_{h['audit_id']}",
                            "timestamp": datetime.fromtimestamp(float(h["created_at"]), tz=UTC).isoformat(),
                            "event_type": f"ALERT_{h['new_state']}",
                            "status": "COMPLETE",
                            "detail": f"{h.get('prev_state') or 'NEW'} -> {h['new_state']} by {h['actor_role']} ({h.get('review_note') or 'no note'})",
                        }
                    )

        report: dict[str, Any] = {
            "report_schema_version": "1.0.0",
            "release_label": "v1.0.0-rc4",
            "generated_at_utc": datetime.now(UTC).isoformat(),
            "actuation_enabled": False,
            "auto_work_order_created": False,
            "causal_claim": False,
            "session": sess,
            "runs_count": len(runs),
            "latest_run": {**latest, "record": rec} if latest else None,
            "attribution": attr,
            "forced_vs_selective": comp,
            "timeline": timeline,
            "hash_note": "PredictionRecord.record_digest verifies canonical model output; report_digest verifies this exported report excluding report_digest itself. Neither establishes legal authenticity.",
        }
        report["report_digest"] = compute_report_digest(report)
        return report

    @router.get("/scenarios")
    def list_scenarios(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _require(authorization, "viewer")
        return {"scenarios": list(SCENARIO_CATALOG), "actuation_enabled": False}

    @router.get("/research")
    def get_research(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _require(authorization, "viewer")
        return load_research_explorer_data()

    @router.post("/sessions")
    def create_session(req: CreateSessionRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "operator")
        _require_demo_mutation(claims, req.asset_id)
        asset = repo.get_asset(claims.tenant_id, req.asset_id)
        if asset is None:
            raise HTTPException(status_code=404, detail=f"Asset '{req.asset_id}' not found in tenant scope")
        if asset.get("asset_type") != "hydraulic_test_rig":
            raise HTTPException(status_code=400, detail="Guided incident scenarios currently support hydraulic_test_rig assets only")
        sid = f"ccs_{uuid.uuid4().hex[:12]}"
        sess = repo.create_demo_session(
            session_id=sid,
            tenant_id=claims.tenant_id,
            asset_id=req.asset_id,
            title=req.title.strip(),
            created_by=claims.user_id,
        )
        return {"session": sess}

    @router.get("/sessions")
    def list_sessions(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        return {"sessions": repo.list_demo_sessions(claims.tenant_id)}

    @router.get("/sessions/{session_id}")
    def get_session(session_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        bundle = _build_report_bundle(claims, session_id)
        runs = repo.list_demo_session_runs(claims.tenant_id, session_id)
        return {"session": bundle["session"], "runs": runs, "latest_run": bundle["latest_run"], "forced_vs_selective": bundle["forced_vs_selective"], "attribution": bundle["attribution"], "timeline": bundle["timeline"], "report_digest": bundle["report_digest"]}

    @router.post("/sessions/{session_id}/run")
    def run_scenario(session_id: str, req: RunScenarioRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "operator")
        sess = _get_session_or_404(claims, session_id)
        _require_demo_mutation(claims, str(sess["asset_id"]))
        spec_meta = SCENARIO_BY_ID[req.scenario_id]
        eff_sev = float(spec_meta["default_severity"] if req.severity is None else req.severity)
        mode = spec_meta["mode"]

        if mode in ("clean", "drop_6ch", "all_missing"):
            corrupt = None if mode == "clean" else mode
            cyc = load_recorded_hydraulic_cycle(cycle_index=req.cycle_index, corrupt_mode=corrupt)
            channels, masks = cyc["channels"], cyc["masks"]
            acq = str(cyc["acquisition_type"])
            synth = bool(cyc["synthetic_or_demo"])
            dataset_id = str(cyc["dataset_id"])
            base_sample_id = str(cyc["sample_id"])
        else:
            cyc = load_recorded_hydraulic_cycle(cycle_index=req.cycle_index, corrupt_mode=None)
            c1, m1, _ = apply_fault_injection(cyc["channels"], cyc["masks"], FaultInjectionSpec(mode="bias_drift", severity=eff_sev, seed=req.seed))
            channels, masks, _ = apply_fault_injection(c1, m1, FaultInjectionSpec(mode="gaussian_noise", severity=eff_sev * 0.6, seed=req.seed + 17))
            acq = f"{cyc['acquisition_type']}_synthetic_drift_noise"
            synth = True
            dataset_id = str(cyc["dataset_id"])
            base_sample_id = f"{cyc['sample_id']}_drift"

        # Guarantee unique sample_id per run while keeping deterministic prefix
        uniq_sid = f"{base_sample_id}_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
        dres = pipeline.diagnose_and_persist(
            tenant_id=claims.tenant_id,
            asset_id=str(sess["asset_id"]),
            sample_id=uniq_sid,
            observed_until=float(time.time()),
            channels=channels,
            masks=masks,
            dataset_id=dataset_id,
            acquisition_type=acq,
            synthetic_or_demo=synth,
            auth_mode="command_center_jwt",
            compute_attribution=True,
            actor_id=claims.user_id,
        )
        diag = dres["diagnostic"]
        rec = diag["record"]
        comp = compute_forced_vs_selective(rec)

        # Compact per-channel telemetry summary (means & valid count, never fake values)
        channel_stats = {}
        for ch in HYDRAULIC_CHANNEL_ORDER[:8]:
            vals = [float(v) for v, m in zip(channels.get(ch, []), masks.get(ch, []), strict=False) if m and v is not None]
            channel_stats[ch] = {"valid_n": len(vals), "mean": round(float(np.mean(vals)), 3) if vals else None}

        run_id = f"ccr_{uuid.uuid4().hex[:12]}"
        summary = {
            "channel_stats": channel_stats,
            "forced_vs_selective": comp,
            "asset_status": dres.get("asset_status"),
            "abstain": bool(rec.get("abstain", False)),
            "reason_codes": list(rec.get("reason_codes") or []),
            "mean_valid_fraction": float((rec.get("quality") or {}).get("mean_valid_fraction", 0.0)),
            "joint_min_confidence": float((rec.get("quality") or {}).get("joint_min_confidence", 0.0)),
        }
        saved_run = repo.save_demo_session_run(
            run_id=run_id,
            session_id=session_id,
            tenant_id=claims.tenant_id,
            asset_id=str(sess["asset_id"]),
            scenario_id=req.scenario_id,
            seed=req.seed,
            severity=eff_sev,
            provenance_label=acq,
            synthetic_or_demo=synth,
            diagnostic_id=diag["diagnostic_id"],
            alert_id=dres["alert_created"]["alert_id"] if dres.get("alert_created") else None,
            record_digest=str(rec.get("record_digest", "")),
            model_id=str(rec.get("model_id", "")),
            registry_generation=(rec.get("evidence") or {}).get("registry_generation"),
            summary=summary,
        )
        next_step = "review" if mode != "clean" else "compare"
        repo.update_demo_session_state(claims.tenant_id, session_id, status="ACTIVE", active_step=next_step)
        bundle = _build_report_bundle(claims, session_id)
        return {
            "run": saved_run,
            "diagnostic": diag,
            "alert_created": dres.get("alert_created"),
            "forced_vs_selective": comp,
            "timeline": bundle["timeline"],
            "report_digest": bundle["report_digest"],
        }

    @router.post("/sessions/{session_id}/ask")
    def ask_assistant(session_id: str, req: AskAssistantRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        sess = _get_session_or_404(claims, session_id)
        runs = repo.list_demo_session_runs(claims.tenant_id, session_id)
        latest = runs[-1] if runs else None
        diag = repo.get_diagnostic(claims.tenant_id, latest["diagnostic_id"]) if (latest and latest.get("diagnostic_id")) else None
        return answer_incident_question(
            question=req.question,
            session=sess,
            latest_run=latest,
            record=diag["record"] if diag else None,
            attribution=diag["attribution"] if diag else None,
        )

    @router.get("/sessions/{session_id}/report.json")
    def export_report_json(session_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        return _build_report_bundle(claims, session_id)

    @router.get("/sessions/{session_id}/report.html")
    def export_report_html(session_id: str, authorization: str | None = Header(default=None)) -> Response:
        claims = _require(authorization, "viewer")
        bundle = _build_report_bundle(claims, session_id)
        fname = sanitize_filename(f"machinasense_{session_id}", ".html")
        return Response(
            content=render_incident_report_html(bundle),
            media_type="text/html; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{fname}"', "Cache-Control": "no-store"},
        )

    @router.post("/sessions/{session_id}/reset")
    def reset_session(session_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        """Reset only this isolated demo session's run links; NEVER deletes real diagnostics or alerts."""
        claims = _require(authorization, "operator")
        sess = _get_session_or_404(claims, session_id)
        _require_demo_mutation(claims, str(sess["asset_id"]))
        updated = repo.reset_demo_session(claims.tenant_id, session_id)
        return {"session": updated, "historical_records_preserved": True}

    return router
