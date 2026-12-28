"""Enterprise multi-tenant v2 FastAPI router with JWT auth, RBAC, Prometheus & digital twin (C134-C136, C144-C147)."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import threading
import time
import uuid
from collections import Counter as PyCounter
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, FastAPI, Header, HTTPException, Query, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from pydantic import BaseModel, ConfigDict, Field

from machinasense.advisory.engine import build_maintenance_advisory
from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNELS
from machinasense.digital_twin.asset_twin import DigitalTwinAsset, build_hydraulic_rig_twin
from machinasense.digital_twin.fleet_simulator import (
    FleetSimConfig,
    ScenarioMode,
    simulate_fleet_telemetry,
)
from machinasense.governance.lifecycle import ModelGovernanceWorkflow
from machinasense.integrations.cmms import build_cmms_advisory_export
from machinasense.reliability import (
    FAULT_MODES,
    FaultInjectionSpec,
    FaultMode,
    compare_shadow_predictions,
    compute_channel_drift,
    run_reliability_lab_sweep,
)
from machinasense.schemas_v2 import TelemetryEnvelopeV2
from machinasense.serving.auth import ROLE_RANK, AuthClaims, JWTAuthService, verify_password
from machinasense.serving.command_center_api import build_command_center_router
from machinasense.serving.diagnostic_service import (
    DiagnosticInputError,
    DiagnosticService,
    ModelUnavailableError,
    UnknownModelError,
)
from machinasense.serving.pipeline import (
    TelemetryInferencePipeline,
    load_recorded_hydraulic_cycle,
)
from machinasense.storage.repository import PlatformRepository

REQ_COUNTER = Counter("machinasense_v2_requests_total", "Total v2 API requests", ["endpoint", "status"])
REQ_LATENCY = Histogram("machinasense_v2_request_latency_seconds", "v2 API request latency", ["endpoint"])
ALERT_COUNTER = Counter("machinasense_v2_alerts_created_total", "Advisory alerts created", ["severity"])
INFER_LATENCY = Histogram("machinasense_v2_inference_latency_seconds", "Diagnostic inference latency")
ABSTAIN_COUNTER = Counter("machinasense_v2_abstentions_total", "Diagnostic UNKNOWN abstentions", ["reason"])
DRIFT_COUNTER = Counter("machinasense_v2_drift_events_total", "Covariate drift events", ["status"])
INCIDENT_COUNTER = Counter("machinasense_v2_incidents_created_total", "Incidents created", ["severity"])
TELEMETRY_COUNTER = Counter("machinasense_v2_telemetry_ingested_total", "Telemetry points ingested", ["outcome"])
RATE_LIMIT_COUNTER = Counter("machinasense_v2_rate_limited_total", "Requests rejected by HTTP 429")
QUEUE_DEPTH_GAUGE = Gauge("machinasense_v2_queue_depth", "In-memory telemetry dispatcher queue depth")
MODELS_LOADED_GAUGE = Gauge("machinasense_v2_models_loaded", "Verified diagnostic models loaded")
_logger_v2 = logging.getLogger("machinasense.platform_api")


class _SlidingWindowRateLimiter:
    """Thread-safe per-client sliding-window limiter (C187)."""

    def __init__(self, max_requests: int = 300, window_s: float = 60.0) -> None:
        self.max_requests = max_requests
        self.window_s = window_s
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            dq = self._hits[key]
            while dq and (now - dq[0]) > self.window_s:
                dq.popleft()
            if len(dq) >= self.max_requests:
                return False
            dq.append(now)
            return True
_REPLAY_SEQ_LOCK = threading.Lock()
_REPLAY_SEQ_CURSOR = int(time.time() * 1000) * 100


def _next_replay_seq_block(count: int) -> int:
    global _REPLAY_SEQ_CURSOR
    with _REPLAY_SEQ_LOCK:
        start = _REPLAY_SEQ_CURSOR
        _REPLAY_SEQ_CURSOR += max(1, count)
        return start


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_id: str = Field(min_length=1, max_length=64)
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class CreateOrgRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)


class CreateUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=8, max_length=256)
    role: Literal["viewer", "operator", "reliability_engineer", "org_admin", "admin"]


class CreateAssetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asset_id: str = Field(min_length=1, max_length=128)
    asset_type: str = Field(default="hydraulic_test_rig", min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=128)
    location: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)


class RegisterDeviceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_id: str = Field(min_length=1, max_length=128)
    asset_id: str = Field(min_length=1, max_length=128)
    protocol: Literal["mqtt", "opcua", "csv", "json", "replay"]


class CreateAlertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asset_id: str = Field(min_length=1, max_length=128)
    severity: Literal["INFO", "WATCH", "DEGRADED", "HIGH", "UNKNOWN"]
    reason_code: str = Field(min_length=1, max_length=64)
    message: str = Field(min_length=1, max_length=512)


class UpdateAlertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: Literal["OPEN", "ACKNOWLEDGED", "ASSIGNED", "RESOLVED", "DISMISSED"] | None = None
    assignee: str | None = None
    review_note: str | None = None


class SimulateTwinRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    load_factor: float = Field(default=1.0, ge=0.1, le=2.5)
    ambient_temp_delta_c: float = Field(default=0.0, ge=-20.0, le=50.0)
    sensor_dropout_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    noise_sigma_factor: float = Field(default=0.0, ge=0.0, le=3.0)
    bias_shift_sigma: float = Field(default=0.0, ge=-5.0, le=5.0)
    network_interruption: bool = False
    operating_shift_pct: float = Field(default=0.0, ge=-100.0, le=100.0)


class MaintenanceNoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(min_length=3, max_length=1000)


class CreateIncidentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asset_id: str = Field(min_length=1, max_length=128)
    diagnostic_id: str | None = None
    alert_id: str | None = None


class ApproveIncidentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    human_approved: bool = True
    export_cmms: bool = False


class CMMSExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    alert_id: str
    asset_id: str
    severity: str
    summary: str
    evidence_digest: str
    human_approved: bool
    model_id: str = "cnn1d_uci447@1.1.0"


class GovernancePromoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model_id: str
    action: Literal["validate", "approve", "promote"]
    notes: str = ""
    automated: bool = False


class SimFleetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario: ScenarioMode = "degradation_ramp"
    n_assets: int = Field(default=3, ge=1, le=12)
    n_steps: int = Field(default=30, ge=5, le=120)
    seed: int = 42


class V2DiagnoseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asset_id: str = Field(min_length=1, max_length=128)
    sample_id: str = Field(min_length=1, max_length=128)
    observed_until: float = Field(ge=0.0)
    channels: dict[str, list[float | None]]
    masks: dict[str, list[bool]] | None = None
    model_id: str | None = None
    dataset_id: str = "uci_hydraulic_447"
    acquisition_type: str = "real_lab_rig"
    synthetic_or_demo: bool = False
    compute_attribution: bool = True


class TelemetryBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    envelopes: list[TelemetryEnvelopeV2] = Field(min_length=1, max_length=5000)
    run_inference: bool = False
    sample_id: str | None = None


class ReplayRecordedRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cycle_index: int | None = Field(default=0, ge=0, le=500)
    corrupt_mode: Literal["all_missing", "drop_6ch", "flatline"] | None = None
    persist_telemetry: bool = True


class OperatorFeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verdict: Literal["CONFIRMED", "FALSE_POSITIVE", "INCONCLUSIVE", "SENSOR_FAULT"]
    note: str = Field(default="", max_length=512)


class ReliabilitySweepModeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: FaultMode
    severity: float = Field(default=0.5, ge=0.0, le=1.0)


class ReliabilityExperimentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    asset_id: str | None = Field(default=None, max_length=128)
    n_cycles: int = Field(default=8, ge=1, le=40)
    seed: int = Field(default=42, ge=0, le=1_000_000)
    modes: list[ReliabilitySweepModeInput] = Field(
        default_factory=lambda: [
            ReliabilitySweepModeInput(mode="clean", severity=0.0),
            ReliabilitySweepModeInput(mode="gaussian_noise", severity=0.5),
            ReliabilitySweepModeInput(mode="drop_channels", severity=0.35),
            ReliabilitySweepModeInput(mode="bias_drift", severity=0.6),
            ReliabilitySweepModeInput(mode="stuck_flatline", severity=0.5),
            ReliabilitySweepModeInput(mode="all_missing", severity=1.0),
        ]
    )


class ShadowCompareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    n_cycles: int = Field(default=5, ge=1, le=20)
    shadow_model_id: str | None = None


def _read_json_if_exists(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def build_platform_router(
    *,
    repo: PlatformRepository,
    auth: JWTAuthService,
    governance: ModelGovernanceWorkflow,
    twins: dict[tuple[str, str], DigitalTwinAsset],
    diagnostic_service: DiagnosticService | None = None,
    pipeline: TelemetryInferencePipeline | None = None,
    allow_demo_public_read: bool = False,
) -> APIRouter:
    router = APIRouter(prefix="/v2", tags=["platform-v2"])
    diag_svc = diagnostic_service or DiagnosticService.from_default_registry(allow_unverified_empty=True)
    pipe = pipeline or TelemetryInferencePipeline(diagnostic_service=diag_svc, repo=repo)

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

    def _assert_tenant(claims: AuthClaims, target_tenant: str) -> None:
        if claims.role != "admin" and claims.tenant_id != target_tenant:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cross-tenant access denied")

    @router.post("/auth/login")
    def login(req: LoginRequest) -> dict[str, Any]:
        t0 = time.perf_counter()
        user = repo.get_user_by_username(req.tenant_id, req.username)
        if user is None or not verify_password(req.password, str(user["password_hash"])):
            REQ_COUNTER.labels("/v2/auth/login", "401").inc()
            raise HTTPException(status_code=401, detail="Invalid credentials")
        tok = auth.issue_token(user_id=str(user["user_id"]), tenant_id=str(user["tenant_id"]), role=str(user["role"]))
        REQ_COUNTER.labels("/v2/auth/login", "200").inc()
        REQ_LATENCY.labels("/v2/auth/login").observe(time.perf_counter() - t0)
        return {
            "access_token": tok,
            "token_type": "bearer",
            "expires_in": auth.access_ttl_s,
            "user": {"user_id": user["user_id"], "tenant_id": user["tenant_id"], "username": user["username"], "role": user["role"]},
        }

    @router.post("/auth/logout")
    def logout(authorization: str | None = Header(default=None)) -> dict[str, bool]:
        if authorization and authorization.startswith("Bearer "):
            with contextlib.suppress(Exception):
                auth.revoke(authorization.split(" ", 1)[1].strip())
        return {"revoked": True}

    @router.get("/auth/oidc")
    def oidc_info() -> dict[str, Any]:
        return auth.oidc_discovery_config()

    @router.get("/orgs")
    def list_orgs(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        return {"orgs": repo.list_orgs(tenant_id=claims.tenant_id, is_global_admin=(claims.role == "admin"))}

    @router.post("/orgs")
    def create_org(req: CreateOrgRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _require(authorization, "admin")
        return repo.create_org(req.tenant_id, req.name)

    @router.get("/users")
    def list_users(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "org_admin")
        return {"users": repo.list_users(claims.tenant_id)}

    @router.post("/users")
    def create_user(req: CreateUserRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "org_admin")
        if req.role == "admin" and claims.role != "admin":
            raise HTTPException(status_code=403, detail="Only global admin can create global admin users")
        return repo.create_user(claims.tenant_id, req.username, req.password, req.role)

    @router.get("/assets")
    def list_assets(tenant_id: str | None = Query(default=None), authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        tid = tenant_id or claims.tenant_id
        _assert_tenant(claims, tid)
        return {"tenant_id": tid, "assets": repo.list_assets(tid)}

    @router.post("/assets")
    def create_asset(req: CreateAssetRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "operator")
        a = repo.upsert_asset(claims.tenant_id, req.asset_id, req.asset_type, req.display_name, location=req.location, metadata=req.metadata)
        twins[(claims.tenant_id, req.asset_id)] = build_hydraulic_rig_twin(claims.tenant_id, req.asset_id)
        return a

    @router.get("/assets/{asset_id}")
    def get_asset(asset_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        a = repo.get_asset(claims.tenant_id, asset_id)
        if a is None:
            raise HTTPException(status_code=404, detail="Asset not found in tenant scope")
        return a

    @router.get("/devices")
    def list_devices(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        return {"devices": repo.list_devices(claims.tenant_id)}

    @router.post("/devices")
    def register_device(req: RegisterDeviceRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "org_admin")
        if repo.get_asset(claims.tenant_id, req.asset_id) is None:
            raise HTTPException(status_code=404, detail="Asset not found in tenant scope")
        return repo.register_device(claims.tenant_id, req.device_id, req.asset_id, req.protocol)

    @router.post("/telemetry")
    def ingest_telemetry(env: TelemetryEnvelopeV2, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "operator")
        _assert_tenant(claims, env.tenant_id)
        if repo.get_asset(env.tenant_id, env.asset_id) is None:
            raise HTTPException(status_code=404, detail="Asset not found in tenant scope")
        return pipe.ingest_envelope(env)

    @router.get("/telemetry/{asset_id}")
    def query_telemetry(
        asset_id: str,
        sensor_id: str | None = Query(default=None),
        limit: int = Query(default=120, ge=1, le=1000),
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        return {"tenant_id": claims.tenant_id, "asset_id": asset_id, "points": repo.query_telemetry(claims.tenant_id, asset_id, sensor_id=sensor_id, limit=limit)}

    @router.get("/alerts")
    def list_alerts(state: str | None = Query(default=None), authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        return {"advisory_only": True, "alerts": repo.list_alerts(claims.tenant_id, state=state)}

    @router.post("/alerts")
    def create_alert(req: CreateAlertRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "operator")
        ALERT_COUNTER.labels(req.severity).inc()
        return repo.create_alert(claims.tenant_id, req.asset_id, req.severity, req.reason_code, req.message)

    @router.patch("/alerts/{alert_id}")
    def update_alert(alert_id: str, req: UpdateAlertRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "operator")
        updated = repo.update_alert(
            claims.tenant_id,
            alert_id,
            state=req.state,
            assignee=req.assignee,
            review_note=req.review_note,
            actor_id=claims.user_id,
            actor_role=claims.role,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Alert not found in tenant scope")
        return updated

    @router.get("/alerts/{alert_id}/history")
    def alert_history(alert_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        return {"alert_id": alert_id, "history": repo.list_alert_history(claims.tenant_id, alert_id)}

    @router.get("/models")
    def list_v2_models(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _require(authorization, "viewer")
        return {"models": diag_svc.list_models(), "advisory_only": True, "actuation_enabled": False}

    @router.get("/fleet/overview")
    def fleet_overview(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        assets = repo.list_assets(claims.tenant_id)
        all_alerts = repo.list_alerts(claims.tenant_id)
        now_s = time.time()
        items = []
        for a in assets:
            aid = str(a["asset_id"])
            diags = repo.list_diagnostics(claims.tenant_id, asset_id=aid, limit=1)
            latest_diag = diags[0] if diags else None
            pts = repo.query_telemetry(claims.tenant_id, aid, limit=1)
            last_pt = pts[0] if pts else None
            open_cnt = sum(1 for al in all_alerts if str(al["asset_id"]) == aid and str(al["state"]) == "OPEN")
            fresh_s = round(max(0.0, now_s - float(last_pt["device_time_s"])), 1) if last_pt else None
            items.append({
                **a,
                "open_alerts": open_cnt,
                "latest_diagnostic": latest_diag,
                "last_telemetry_time_s": float(last_pt["device_time_s"]) if last_pt else None,
                "freshness_s": fresh_s,
                "acquisition_type": (
                    latest_diag["acquisition_type"] if latest_diag
                    else (str(last_pt["acquisition_type"]) if last_pt else "no_data")
                ),
            })
        return {"tenant_id": claims.tenant_id, "assets": items, "advisory_only": True, "actuation_enabled": False}

    @router.post("/diagnose")
    def v2_diagnose(req: V2DiagnoseRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "operator")
        try:
            res = pipe.diagnose_and_persist(
                tenant_id=claims.tenant_id,
                asset_id=req.asset_id,
                sample_id=req.sample_id,
                observed_until=req.observed_until,
                channels=req.channels,
                masks=req.masks,
                dataset_id=req.dataset_id,
                acquisition_type=req.acquisition_type,
                synthetic_or_demo=req.synthetic_or_demo,
                auth_mode="jwt_hs256",
                model_id=req.model_id,
                compute_attribution=req.compute_attribution,
                actor_id=claims.user_id,
            )
            REQ_COUNTER.labels("/v2/diagnose", "200").inc()
            return res
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ModelUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except UnknownModelError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except DiagnosticInputError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/diagnostics")
    def list_v2_diagnostics(
        asset_id: str | None = Query(default=None),
        limit: int = Query(default=30, ge=1, le=200),
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        return {"tenant_id": claims.tenant_id, "diagnostics": repo.list_diagnostics(claims.tenant_id, asset_id=asset_id, limit=limit)}

    @router.get("/diagnostics/{diagnostic_id}")
    def get_v2_diagnostic(diagnostic_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        d = repo.get_diagnostic(claims.tenant_id, diagnostic_id)
        if d is None:
            raise HTTPException(status_code=404, detail="Diagnostic record not found in tenant scope")
        return d

    @router.get("/diagnostics/{diagnostic_id}/attribution")
    def get_v2_attribution(diagnostic_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        d = repo.get_diagnostic(claims.tenant_id, diagnostic_id)
        if d is None:
            raise HTTPException(status_code=404, detail="Diagnostic record not found in tenant scope")
        if d.get("attribution") is None:
            raise HTTPException(status_code=404, detail="Attribution was not computed for this diagnostic record")
        return {"diagnostic_id": diagnostic_id, "attribution": d["attribution"]}

    @router.post("/telemetry/batch")
    def ingest_telemetry_batch(req: TelemetryBatchRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "operator")
        inserted = dups = rejected = 0
        last_asset = ""
        if req.run_inference and len({(e.tenant_id, e.asset_id) for e in req.envelopes}) > 1:
            raise HTTPException(status_code=422, detail="Inference batch must target a single tenant and asset")
        # Validate the entire batch before doing writes.
        for env in req.envelopes:
            _assert_tenant(claims, env.tenant_id)
            if repo.get_asset(env.tenant_id, env.asset_id) is None:
                raise HTTPException(status_code=404, detail="Asset not found in tenant scope")
        for env in req.envelopes:
            out = pipe.ingest_envelope(env)
            if not out["accepted"]:
                rejected += 1
            elif out["duplicate"]:
                dups += 1
                last_asset = env.asset_id
            else:
                inserted += 1
                last_asset = env.asset_id
        diag_out = None
        if req.run_inference and last_asset:
            sid = req.sample_id or f"batch_{int(time.time() * 1000)}"
            try:
                diag_out = pipe.run_buffered_cycle(
                    tenant_id=req.envelopes[-1].tenant_id, asset_id=last_asset, sample_id=sid, auth_mode="jwt_hs256"
                )
            except ModelUnavailableError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {"inserted": inserted, "duplicates": dups, "rejected": rejected, "pipeline": diag_out}

    def _ensure_twin(tenant_id: str, asset_id: str) -> DigitalTwinAsset | None:
        tw = twins.get((tenant_id, asset_id))
        if tw is not None:
            return tw
        asset = repo.get_asset(tenant_id, asset_id)
        if asset is None or asset["asset_type"] != "hydraulic_test_rig":
            return None
        tw = build_hydraulic_rig_twin(tenant_id, asset_id)
        if hasattr(repo, "get_digital_twin_state"):
            saved_state = repo.get_digital_twin_state(tenant_id, asset_id)
            if saved_state:
                tw.restore_from_state(saved_state)
        twins[(tenant_id, asset_id)] = tw
        return tw

    def _sync_twin_from_diag(tenant_id: str, asset_id: str, saved_diag: dict[str, Any]) -> None:
        tw = _ensure_twin(tenant_id, asset_id)
        if tw is None:
            return
        rec = saved_diag["record"]
        tw.apply_measured_diagnosis(
            labels=rec["predicted_labels"],
            probabilities=rec["component_probabilities"],
            uncertainty=rec["uncertainty"],
            observed_until_s=float(rec["observed_until"]),
            model_id=str(rec["model_id"]),
        )
        if hasattr(repo, "save_digital_twin"):
            repo.save_digital_twin(
                tenant_id=tenant_id,
                asset_id=asset_id,
                asset_type=tw.asset_type,
                active_model_id=tw.active_model_id,
                state=tw.snapshot(),
            )

    @router.post("/assets/{asset_id}/replay-recorded")
    def replay_recorded_cycle(asset_id: str, req: ReplayRecordedRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "operator")
        asset = repo.get_asset(claims.tenant_id, asset_id)
        if asset is None:
            raise HTTPException(status_code=404, detail="Asset not found in tenant scope")
        if asset["asset_type"] != "hydraulic_test_rig":
            raise HTTPException(status_code=400, detail=f"Recorded hydraulic replay unsupported for asset_type='{asset['asset_type']}'")
        bundle = load_recorded_hydraulic_cycle(cycle_index=req.cycle_index, corrupt_mode=req.corrupt_mode)
        base_t = time.time() - 60.0
        n_persisted = 0
        if req.persist_telemetry:
            # Persist 60s window for primary UI channels in ONE atomic transaction (C206 optimization)
            seq_base = _next_replay_seq_block(30)
            batch_envs: list[TelemetryEnvelopeV2] = []
            now_ingest = round(time.time(), 3)
            for ch in ("PS1", "TS1", "VS1", "FS1", "EPS1", "CE"):
                vals = bundle["channels"][ch]
                step = max(1, len(vals) // 30)
                sampled = vals[::step][:30]
                for i, v in enumerate(sampled):
                    flags = ("MISSING",) if v is None else (("CORRUPTED_FLATLINE",) if req.corrupt_mode == "flatline" else ())
                    dev_t = round(base_t + i * 2.0, 3)
                    batch_envs.append(
                        TelemetryEnvelopeV2(
                            tenant_id=claims.tenant_id,
                            asset_id=asset_id,
                            sensor_id=ch,
                            source_protocol="replay",
                            acquisition_type="synthetic_fixture" if bundle["synthetic_or_demo"] else "real_lab_rig",
                            sequence=seq_base + i,
                            device_time_s=dev_t,
                            ingest_time_s=max(dev_t, now_ingest),
                            unit=HYDRAULIC_CHANNELS[ch].unit,
                            value=v,
                            quality_flags=flags,
                        )
                    )
            if hasattr(repo, "insert_telemetry_batch"):
                n_persisted = int(repo.insert_telemetry_batch(batch_envs))
            else:
                n_persisted = sum(1 for env in batch_envs if repo.insert_telemetry_idempotent(env))
        sid = f"{bundle['sample_id']}_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
        try:
            res = pipe.diagnose_and_persist(
                tenant_id=claims.tenant_id,
                asset_id=asset_id,
                sample_id=sid,
                observed_until=round(base_t + 60.0, 3),
                channels=bundle["channels"],
                masks=bundle["masks"],
                dataset_id=bundle["dataset_id"],
                acquisition_type=bundle["acquisition_type"],
                synthetic_or_demo=bool(bundle["synthetic_or_demo"]),
                auth_mode="jwt_hs256",
                compute_attribution=True,
                actor_id=claims.user_id,
            )
        except ModelUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        rec_body = res["diagnostic"]["record"]
        INFER_LATENCY.observe(float(rec_body.get("latency_ms", 0.0)) / 1000.0)
        if rec_body.get("abstain"):
            for rc in rec_body.get("reason_codes", ["UNKNOWN"]):
                ABSTAIN_COUNTER.labels(str(rc)).inc()
        dr_st = str((res.get("drift_report") or {}).get("status", ""))
        if dr_st in ("WATCH", "SHIFT_DETECTED"):
            DRIFT_COUNTER.labels(dr_st).inc()
        if res.get("alert_created") is not None:
            ALERT_COUNTER.labels(str(res["alert_created"]["severity"])).inc()
        TELEMETRY_COUNTER.labels("accepted").inc(n_persisted)
        _sync_twin_from_diag(claims.tenant_id, asset_id, res["diagnostic"])
        if res.get("alert_created") is not None and hasattr(repo, "save_incident_report"):
            adv = build_maintenance_advisory(
                tenant_id=claims.tenant_id,
                asset_id=asset_id,
                asset_status=str(res["asset_status"]),
                diagnostic=res["diagnostic"],
                reliability_policy=res.get("reliability_policy"),
                alerts=[res["alert_created"]],
            )
            inc = repo.save_incident_report(
                tenant_id=claims.tenant_id,
                asset_id=asset_id,
                diagnostic_id=res["diagnostic"]["diagnostic_id"],
                alert_id=res["alert_created"]["alert_id"],
                severity=str(adv["advisory_severity"]),
                advisory=adv,
                record_digest=str(adv["advisory_digest"]),
            )
            INCIDENT_COUNTER.labels(str(adv["advisory_severity"])).inc()
            res["incident_created"] = inc
        return {**res, "telemetry_points_persisted": n_persisted, "sample_id": sid, "corrupt_mode": req.corrupt_mode}

    @router.get("/prognostics/trajectories")
    def prognostics_trajectories(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _require(authorization, "viewer")
        phm_full = _read_json_if_exists(Path("artifacts/qualification/qual_20261221_f01_f25/experiment_reports/phm2012_full_report.json"))
        cmapss = _read_json_if_exists(Path("artifacts/runs/stage4_cmapss/cmapss_summary.json"))
        cmapss_adv = _read_json_if_exists(Path("artifacts/runs/stage4_cmapss/cmapss_advanced.json"))
        c156_ew = _read_json_if_exists(Path("artifacts/qualification/qual_20261222_v04/c156_early_warning_recompute.json"))
        return {
            "note": "Real evaluated longitudinal trajectories only; hydraulic cycle-end classification is NEVER presented as early warning.",
            "phm2012_full": {
                "acquisition_type": "real_lab_rig",
                "metrics": phm_full.get("metrics_official_11_test_bearings") if phm_full else None,
                "per_bearing_rf": phm_full.get("per_bearing_predictions", {}).get("random_forest") if phm_full else None,
                "early_warning": phm_full.get("causal_early_warning") if phm_full else None,
            },
            "cmapss_simulated": {
                "acquisition_type": "simulated_trajectory",
                "summary": cmapss,
                "advanced": cmapss_adv,
                "c156_corrected_early_warning": c156_ew,
            },
        }

    @router.post("/cmms/export")
    def export_cmms(req: CMMSExportRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "reliability_engineer")
        try:
            return build_cmms_advisory_export(
                tenant_id=claims.tenant_id,
                asset_id=req.asset_id,
                alert_id=req.alert_id,
                severity=req.severity,
                summary=req.summary,
                evidence_digest=req.evidence_digest,
                reviewed_by=claims.user_id,
                human_approved=req.human_approved,
                model_id=req.model_id,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @router.get("/digital-twin/{asset_id}")
    def get_twin(asset_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        tw = _ensure_twin(claims.tenant_id, asset_id)
        if tw is None:
            raise HTTPException(status_code=404, detail="Digital twin not found in tenant scope")
        snap = tw.snapshot()
        if hasattr(repo, "list_maintenance_records"):
            snap["maintenance_history"] = repo.list_maintenance_records(claims.tenant_id, asset_id)
        return snap

    @router.post("/digital-twin/{asset_id}/simulate")
    def sim_twin(asset_id: str, req: SimulateTwinRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        tw = _ensure_twin(claims.tenant_id, asset_id)
        if tw is None:
            raise HTTPException(status_code=404, detail="Digital twin not found in tenant scope")
        # Strictly read-only simulation: NEVER calls save_digital_twin or mutates measured components!
        return tw.simulate_operating_condition(
            load_factor=req.load_factor,
            ambient_temp_delta_c=req.ambient_temp_delta_c,
            sensor_dropout_ratio=req.sensor_dropout_ratio,
            noise_sigma_factor=req.noise_sigma_factor,
            bias_shift_sigma=req.bias_shift_sigma,
            network_interruption=req.network_interruption,
            operating_shift_pct=req.operating_shift_pct,
        )

    @router.get("/maintenance/{asset_id}")
    def list_maintenance(asset_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        if repo.get_asset(claims.tenant_id, asset_id) is None:
            raise HTTPException(status_code=404, detail="Asset not found in tenant scope")
        return {"asset_id": asset_id, "records": repo.list_maintenance_records(claims.tenant_id, asset_id)}

    @router.post("/maintenance/{asset_id}")
    def add_maintenance(asset_id: str, req: MaintenanceNoteRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "operator")
        if repo.get_asset(claims.tenant_id, asset_id) is None:
            raise HTTPException(status_code=404, detail="Asset not found in tenant scope")
        return repo.add_maintenance_record(tenant_id=claims.tenant_id, asset_id=asset_id, note=req.note, author=claims.user_id)

    @router.get("/advisory/{asset_id}")
    def get_asset_advisory(asset_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        asset = repo.get_asset(claims.tenant_id, asset_id)
        if asset is None:
            raise HTTPException(status_code=404, detail="Asset not found in tenant scope")
        diags = repo.list_diagnostics(claims.tenant_id, asset_id=asset_id, limit=1)
        alerts = [a for a in repo.list_alerts(claims.tenant_id) if str(a["asset_id"]) == asset_id]
        return build_maintenance_advisory(
            tenant_id=claims.tenant_id,
            asset_id=asset_id,
            asset_status=str(asset["status"]),
            diagnostic=diags[0] if diags else None,
            reliability_policy=None,
            alerts=alerts,
        )

    @router.get("/incidents")
    def list_incidents(asset_id: str | None = Query(default=None), authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        return {"tenant_id": claims.tenant_id, "incidents": repo.list_incidents(claims.tenant_id, asset_id=asset_id)}

    @router.post("/incidents")
    def create_incident(req: CreateIncidentRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "operator")
        asset = repo.get_asset(claims.tenant_id, req.asset_id)
        if asset is None:
            raise HTTPException(status_code=404, detail="Asset not found in tenant scope")
        diag = repo.get_diagnostic(claims.tenant_id, req.diagnostic_id) if req.diagnostic_id else None
        if diag is None:
            diags = repo.list_diagnostics(claims.tenant_id, asset_id=req.asset_id, limit=1)
            diag = diags[0] if diags else None
        alerts = [a for a in repo.list_alerts(claims.tenant_id) if str(a["asset_id"]) == req.asset_id]
        adv = build_maintenance_advisory(
            tenant_id=claims.tenant_id,
            asset_id=req.asset_id,
            asset_status=str(asset["status"]),
            diagnostic=diag,
            reliability_policy=None,
            alerts=alerts,
        )
        return repo.save_incident_report(
            tenant_id=claims.tenant_id,
            asset_id=req.asset_id,
            diagnostic_id=diag["diagnostic_id"] if diag else None,
            alert_id=req.alert_id,
            severity=str(adv["advisory_severity"]),
            advisory=adv,
            record_digest=str(adv["advisory_digest"]),
        )

    @router.post("/incidents/{incident_id}/approve")
    def approve_incident_route(incident_id: str, req: ApproveIncidentRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "reliability_engineer")
        if not req.human_approved:
            raise HTTPException(status_code=403, detail="Explicit human_approved=true required")
        inc = repo.approve_incident(claims.tenant_id, incident_id, claims.user_id)
        if inc is None:
            raise HTTPException(status_code=404, detail="Incident not found in tenant scope")
        cmms_payload = None
        if req.export_cmms:
            cmms_payload = build_cmms_advisory_export(
                tenant_id=claims.tenant_id,
                asset_id=str(inc["asset_id"]),
                alert_id=str(inc["alert_id"] or inc["incident_id"]),
                severity=str(inc["severity"]),
                summary=f"Reviewed incident {incident_id}: {'; '.join(inc['advisory'].get('recommended_inspection_steps', [])[:2])}",
                evidence_digest=str(inc["record_digest"]),
                reviewed_by=claims.user_id,
                human_approved=True,
                model_id=str(inc["advisory"].get("supporting_references", {}).get("model_id") or "cnn1d_uci447@1.1.0"),
            )
        return {"incident": inc, "cmms_export": cmms_payload, "auto_work_order_created": False, "actuation_enabled": False}

    @router.post("/simulator/fleet")
    def run_sim(req: SimFleetRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "operator")
        envs = simulate_fleet_telemetry(FleetSimConfig(tenant_id=claims.tenant_id, n_assets=req.n_assets, n_steps=req.n_steps, seed=req.seed, scenario=req.scenario))
        inserted = sum(1 for e in envs if repo.insert_telemetry_idempotent(e))
        return {"scenario": req.scenario, "generated": len(envs), "inserted": inserted, "acquisition_type": "simulated_fleet"}

    @router.get("/governance/models")
    def gov_models(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _require(authorization, "viewer")
        return {"models": governance.list_records()}

    @router.get("/observability/summary")
    def observability_summary(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        """Real live operational telemetry snapshot for Control Room dashboard (C184)."""
        claims = _require(authorization, "viewer")
        diags = repo.list_diagnostics(claims.tenant_id, limit=100)
        alerts = repo.list_alerts(claims.tenant_id)
        incs = repo.list_incidents(claims.tenant_id, limit=100) if hasattr(repo, "list_incidents") else []
        n_diag = len(diags)
        n_abst = sum(1 for d in diags if d["record"].get("abstain"))
        lats = sorted(float(d["record"].get("latency_ms", 0.0)) for d in diags)
        reasons = PyCounter(rc for d in diags for rc in d["record"].get("reason_codes", []))
        return {
            "tenant_id": claims.tenant_id,
            "db_healthy": bool(repo.ping()),
            "models_loaded": len(diag_svc.registry),
            "diagnostics_recent": n_diag,
            "abstention_rate_recent": round(n_abst / n_diag, 4) if n_diag else 0.0,
            "infer_latency_p50_ms": round(lats[len(lats) // 2], 3) if lats else None,
            "infer_latency_p95_ms": round(lats[min(len(lats) - 1, int(0.95 * len(lats)))], 3) if lats else None,
            "open_alerts": sum(1 for a in alerts if a["state"] == "OPEN"),
            "total_alerts": len(alerts),
            "open_incidents": sum(1 for i in incs if i["state"] == "OPEN"),
            "total_incidents": len(incs),
            "top_reason_codes": dict(reasons.most_common(6)),
            "actuation_enabled": False,
        }

    # --- Phase XVII (C164, C165, C166, C167): Advanced Reliability Lab ---

    @router.post("/diagnostics/{diagnostic_id}/feedback")
    def submit_diagnostic_feedback(
        diagnostic_id: str,
        req: OperatorFeedbackRequest,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        claims = _require(authorization, "operator")
        diag = repo.get_diagnostic(claims.tenant_id, diagnostic_id)
        if diag is None:
            raise HTTPException(status_code=404, detail="Diagnostic record not found in tenant scope")
        return repo.save_operator_feedback(
            tenant_id=claims.tenant_id,
            diagnostic_id=diagnostic_id,
            actor_id=claims.user_id,
            actor_role=claims.role,
            verdict=req.verdict,
            note=req.note,
        )

    @router.get("/diagnostics/{diagnostic_id}/feedback")
    def list_diagnostic_feedback(diagnostic_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        diag = repo.get_diagnostic(claims.tenant_id, diagnostic_id)
        if diag is None:
            raise HTTPException(status_code=404, detail="Diagnostic record not found in tenant scope")
        return {"diagnostic_id": diagnostic_id, "feedback": repo.list_operator_feedback(claims.tenant_id, diagnostic_id)}

    @router.get("/reliability/modes")
    def reliability_modes(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _require(authorization, "viewer")
        return {"modes": list(FAULT_MODES), "advisory_only": True, "actuation_enabled": False}

    @router.get("/reliability/drift/{asset_id}")
    def reliability_drift(
        asset_id: str,
        limit: int = Query(default=240, ge=10, le=1000),
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        if repo.get_asset(claims.tenant_id, asset_id) is None:
            raise HTTPException(status_code=404, detail="Asset not found in tenant scope")
        try:
            st = diag_svc.select_model()
        except ModelUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        pts = repo.query_telemetry(claims.tenant_id, asset_id, limit=limit)
        report = compute_channel_drift(pts, st.scaler)
        return {"tenant_id": claims.tenant_id, "asset_id": asset_id, "model_id": st.model_id, **report}

    @router.post("/reliability/experiments")
    def run_reliability_experiment(
        req: ReliabilityExperimentRequest,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        claims = _require(authorization, "operator")
        if req.asset_id and repo.get_asset(claims.tenant_id, req.asset_id) is None:
            raise HTTPException(status_code=404, detail="Asset not found in tenant scope")
        cycles = [load_recorded_hydraulic_cycle(cycle_index=i) for i in range(req.n_cycles)]
        specs = [FaultInjectionSpec(mode=m.mode, severity=m.severity, seed=req.seed) for m in req.modes]
        try:
            summary = run_reliability_lab_sweep(
                diag_svc=diag_svc,
                cycles=cycles,
                modes=specs,
                tenant_id=claims.tenant_id,
                asset_id=req.asset_id,
            )
        except ModelUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        mode_tag = ",".join(m.mode for m in req.modes)[:60]
        return repo.save_reliability_experiment(
            tenant_id=claims.tenant_id,
            asset_id=req.asset_id,
            actor_id=claims.user_id,
            fault_mode=mode_tag,
            seed=req.seed,
            n_samples=req.n_cycles,
            summary=summary,
            record_digest=str(summary["record_digest"]),
        )

    @router.get("/reliability/experiments")
    def list_reliability_experiments(
        limit: int = Query(default=20, ge=1, le=100),
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        return {"tenant_id": claims.tenant_id, "experiments": repo.list_reliability_experiments(claims.tenant_id, limit=limit)}

    @router.get("/reliability/experiments/{run_id}")
    def get_reliability_experiment(run_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        exp = repo.get_reliability_experiment(claims.tenant_id, run_id)
        if exp is None:
            raise HTTPException(status_code=404, detail="Reliability experiment not found in tenant scope")
        return exp

    @router.post("/reliability/shadow-compare")
    def shadow_compare(req: ShadowCompareRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "operator")
        try:
            primary_st = diag_svc.select_model()
            shadow_id = req.shadow_model_id or primary_st.model_id
            diag_svc.select_model(shadow_id)
        except ModelUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except UnknownModelError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        prim_recs: list[dict[str, Any]] = []
        shad_recs: list[dict[str, Any]] = []
        for i in range(req.n_cycles):
            cyc = load_recorded_hydraulic_cycle(cycle_index=i)
            pr, _ = diag_svc.diagnose(
                sample_id=f"shadow_p_{i}", work_unit_id="shadow_lab", dataset_id=cyc["dataset_id"],
                group_id="shadow_lab", observed_until=float(i + 1) * 60.0, channels=cyc["channels"],
                masks=cyc["masks"], model_id=primary_st.model_id, tenant_id=claims.tenant_id,
                auth_mode="shadow_compare",
            )
            sr, _ = diag_svc.diagnose(
                sample_id=f"shadow_s_{i}", work_unit_id="shadow_lab", dataset_id=cyc["dataset_id"],
                group_id="shadow_lab", observed_until=float(i + 1) * 60.0, channels=cyc["channels"],
                masks=cyc["masks"], model_id=shadow_id, tenant_id=claims.tenant_id,
                auth_mode="shadow_compare",
            )
            prim_recs.append(pr.model_dump(mode="json"))
            shad_recs.append(sr.model_dump(mode="json"))
        return compare_shadow_predictions(prim_recs, shad_recs)

    @router.post("/governance/models/transition")
    def gov_transition(req: GovernancePromoteRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        # Global promotion requires global admin (closing legacy governance bypass! C221/C224).
        min_role = "admin" if req.action == "promote" else "reliability_engineer"
        claims = _require(authorization, min_role)
        try:
            if req.action == "validate":
                rec = governance.mark_validated(req.model_id, reviewer=claims.user_id, notes=req.notes)
            elif req.action == "approve":
                rec = governance.approve_for_promotion(req.model_id, approver=claims.user_id, role=claims.role)
            else:
                rec = governance.promote(req.model_id, actor=claims.user_id, automated=req.automated)
            return {"model_id": rec.model_id, "state": rec.state, "approvals": rec.approvals}
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- Phase XX/XXI (C203, C208, C212, C213): Shared CAS Registry Promotion, Leases & Demo Reset ---

    @router.get("/registry/models")
    def list_registry_models(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _require(authorization, "viewer")
        diag_svc.sync_active_from_store(repo)
        shared_state = repo.get_registry_state() if hasattr(repo, "get_registry_state") else None
        return {
            "active_model_id": diag_svc.active_model_id,
            "generation": int(shared_state["generation"]) if shared_state else 1,
            "previous_model_id": shared_state.get("previous_model_id") if shared_state else None,
            "loaded_models": diag_svc.list_models(),
            "actuation_enabled": False,
        }

    @router.get("/registry/audit")
    def list_registry_audit(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        # Global model governance audit contains cross-tenant actor history -> global admin only (C224).
        _require(authorization, "admin")
        aud = repo.list_model_governance_audit() if hasattr(repo, "list_model_governance_audit") else []
        return {"audit": aud}

    @router.post("/registry/promote")
    def promote_registry_model(req: dict[str, Any], authorization: str | None = Header(default=None)) -> dict[str, Any]:
        # Global shared model switch requires global admin (NOT tenant-scoped reliability_engineer! C212).
        claims = _require(authorization, "admin")
        target = str(req.get("model_id", "")).strip()
        if not target:
            raise HTTPException(status_code=422, detail="model_id is required")
        if not bool(req.get("human_approved", False)):
            raise HTTPException(status_code=403, detail="Explicit human_approved=true required for promotion")
        if target not in diag_svc.registry:
            raise HTTPException(status_code=404, detail=f"Unknown or unverified model_id '{target}'")
        if hasattr(repo, "cas_promote_model"):
            cur_st = repo.ensure_registry_state(diag_svc.active_model_id or target)
            exp_gen = int(req.get("expected_generation", cur_st["generation"]))
            ok, new_st = repo.cas_promote_model(
                to_model_id=target,
                expected_generation=exp_gen,
                actor_id=claims.user_id,
                action="PROMOTE",
            )
            if not ok:
                raise HTTPException(status_code=409, detail={"error": "CONFLICT", "message": "Generation mismatch; reload registry state", "state": new_st})
            diag_svc.active_model_id = target
            return {"promoted": True, "actor": claims.user_id, "state": new_st}
        state = diag_svc.promote_active_model(target)
        return {"promoted": True, "actor": claims.user_id, "state": state}

    @router.post("/registry/rollback")
    def rollback_registry_model(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "admin")
        if hasattr(repo, "cas_promote_model"):
            cur_st = repo.get_registry_state()
            if cur_st is None or not cur_st.get("previous_model_id"):
                raise HTTPException(status_code=409, detail="No verified previous model available for coordinated rollback")
            prev = str(cur_st["previous_model_id"])
            if prev not in diag_svc.registry:
                raise HTTPException(status_code=409, detail="Previous model bundle not loaded/verified")
            ok, new_st = repo.cas_promote_model(
                to_model_id=prev,
                expected_generation=int(cur_st["generation"]),
                actor_id=claims.user_id,
                action="ROLLBACK",
            )
            if not ok:
                raise HTTPException(status_code=409, detail={"error": "CONFLICT", "state": new_st})
            diag_svc.active_model_id = prev
            return {"rolled_back": True, "actor": claims.user_id, "state": new_st}
        try:
            state = diag_svc.rollback_active_model()
        except Exception as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"rolled_back": True, "actor": claims.user_id, "state": state}

    @router.post("/assets/{asset_id}/lease")
    def acquire_lease_route(asset_id: str, req: dict[str, Any], authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "operator")
        if repo.get_asset(claims.tenant_id, asset_id) is None:
            raise HTTPException(status_code=404, detail="Asset not found in tenant scope")
        raw_owner = str(req.get("owner_id", "")).strip()
        if raw_owner and (len(raw_owner) > 64 or not all(ch.isalnum() or ch in "_-:" for ch in raw_owner)):
            raise HTTPException(status_code=422, detail="Invalid owner_id format")
        # Bind lease identity to authenticated principal to prevent spoofing (C222/C224).
        owner_id = f"{claims.user_id}:{raw_owner}" if raw_owner else claims.user_id
        try:
            ttl_s = float(req.get("ttl_s", 30.0))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="ttl_s must be numeric") from exc
        if ttl_s < 1.0 or ttl_s > 300.0:
            raise HTTPException(status_code=422, detail="ttl_s must be within [1, 300]")
        ok, lease = repo.acquire_asset_lease(claims.tenant_id, asset_id, owner_id, ttl_s=ttl_s)
        if not ok:
            raise HTTPException(status_code=409, detail={"error": "LEASE_HELD", "lease": lease})
        return {"acquired": True, "lease": lease}

    @router.post("/assets/{asset_id}/lease/commit")
    def commit_fenced_window_route(asset_id: str, req: dict[str, Any], authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "operator")
        raw_owner = str(req.get("owner_id", "")).strip()
        owner_id = f"{claims.user_id}:{raw_owner}" if raw_owner else claims.user_id
        window_id = str(req.get("window_id", "")).strip()
        if not window_id:
            raise HTTPException(status_code=422, detail="window_id is required")
        token = int(req.get("fencing_token", -1))
        wm = float(req.get("watermark_time_s", 0.0))
        if hasattr(repo, "commit_fenced_window") and not repo.commit_fenced_window(claims.tenant_id, asset_id, window_id, owner_id, token, wm):
            raise HTTPException(status_code=409, detail={"error": "STALE_FENCE_OR_DUPLICATE_WINDOW"})
        return {"committed": True, "window_id": window_id, "fencing_token": token}

    @router.post("/demo/reset")
    def demo_reset(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "admin")
        if os.environ.get("MACHINASENSE_ENV", "local").lower() == "production":
            raise HTTPException(status_code=403, detail="Demo reset disabled in production mode")
        if claims.tenant_id != "demo_org":
            raise HTTPException(status_code=403, detail="Demo reset allowed only on isolated demo_org tenant")
        repo.upsert_asset("demo_org", "hyd_rig_01", "hydraulic_test_rig", "Hydraulic Rig 01 (UCI 447 Profile)", location="Lab Bay A", status="NORMAL")
        return {"reset": True, "tenant_id": "demo_org", "asset_status": "NORMAL", "actuation_enabled": False}

    @router.get("/research/summary")
    def research_summary(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        if not allow_demo_public_read:
            _require(authorization, "viewer")
        return {
            "matrix_v1_1": _read_json_if_exists(Path("artifacts/runs/matrix_uci447_3seed/matrix_summary.json")),
            "v1_3_fusion": _read_json_if_exists(Path("artifacts/runs/matrix_uci447_v13_bal/v13_summary.json")),
            "phase12": _read_json_if_exists(Path("artifacts/runs/phase12_research/phase12_summary.json")),
            "cmapss": _read_json_if_exists(Path("artifacts/runs/stage4_cmapss/cmapss_summary.json")),
            "cmapss_advanced": _read_json_if_exists(Path("artifacts/runs/stage4_cmapss/cmapss_advanced.json")),
            "cwru_transfer": _read_json_if_exists(Path("artifacts/runs/stage7_cwru_transfer/cwru_transfer_summary.json")),
            "cwru_spectral": _read_json_if_exists(Path("artifacts/runs/stage7_cwru_transfer/cwru_severity_spectral.json")),
            "ai4i": _read_json_if_exists(Path("artifacts/runs/stage4_ai4i/ai4i_summary.json")),
            "edge_onnx": _read_json_if_exists(Path("artifacts/benchmarks/phase15_onnx_benchmark.json")),
            "registry_bundle": _read_json_if_exists(
                Path("artifacts/registry/bundles") / f"{(diag_svc.active_model_id or 'ensemble_uci447@1.0.0').replace('@', '__')}/bundle.json"
            ),
        }

    return router


def create_platform_app(
    *,
    db_path: Path | str = "artifacts/platform.db",
    environment: str | None = None,
    dsn: str | None = None,
    jwt_secret: str | None = None,
    seed_demo_tenant: bool | None = None,
    demo_admin_password: str | None = None,
    rate_limit_per_min: int = 300,
    max_body_bytes: int = 2 * 1024 * 1024,
) -> FastAPI:
    """Create full standalone v2 platform FastAPI app with security headers, rate limits, X-Request-ID & Prometheus /metrics.

    In ``environment='production'``, missing ``MACHINASENSE_DATABASE_URL`` fails closed
    (refuses silent SQLite fallback) and ``seed_demo_tenant`` defaults to ``False``.
    """
    from machinasense.storage.pg_repository import PostgresPlatformRepository

    app = FastAPI(
        title="MachinaSense-X Industrial Intelligence Platform",
        version="1.0.0-rc4",
        description=(
            "Uncertainty-aware industrial condition monitoring, read-only connectivity, digital twin, "
            "and human-reviewed advisory platform. actuation_enabled=false; auto_work_order_created=false."
        ),
    )
    origins = [o.strip() for o in os.environ.get("MACHINASENSE_CORS_ORIGINS", "http://127.0.0.1:5173,http://localhost:5173").split(",") if o.strip()]
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=True, allow_methods=["GET", "POST", "PATCH", "OPTIONS"], allow_headers=["Authorization", "Content-Type", "X-Request-ID"])
    limiter = _SlidingWindowRateLimiter(max_requests=rate_limit_per_min, window_s=60.0)
    ops_stats: dict[str, Any] = {"requests": 0, "errors": 0, "rate_limited": 0, "latencies_ms": deque(maxlen=500)}
    app.state.ops_stats = ops_stats

    @app.exception_handler(RequestValidationError)
    async def sanitized_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        rid = getattr(request.state, "request_id", uuid.uuid4().hex[:12])
        safe_errors = [{"loc": list(e.get("loc", ())), "msg": str(e.get("msg", "Invalid input")), "type": str(e.get("type", "value_error"))} for e in exc.errors()]
        return JSONResponse(status_code=422, content={"error": {"code": "VALIDATION_ERROR", "message": "Request validation failed", "request_id": rid}, "detail": safe_errors})

    @app.middleware("http")
    async def security_headers_and_correlation(request: Request, call_next):
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
        request.state.request_id = rid
        cl = request.headers.get("content-length")
        if cl and cl.isdigit() and int(cl) > max_body_bytes:
            ops_stats["errors"] += 1
            return JSONResponse(
                status_code=413,
                headers={"X-Request-ID": rid},
                content={"error": {"code": "PAYLOAD_TOO_LARGE", "message": "Request body exceeds limit", "request_id": rid}, "detail": "Payload too large"},
            )
        client_ip = request.client.host if request.client else "unknown"
        if request.url.path.startswith("/v2/"):
            try:
                client_key = hashlib.sha256(client_ip.encode("utf-8")).hexdigest()
                allowed = await run_in_threadpool(repo.allow_shared_request, client_key, rate_limit_per_min, 60.0)
            except Exception:
                ops_stats["errors"] += 1
                return JSONResponse(
                    status_code=503, headers={"X-Request-ID": rid},
                    content={"error": {"code": "RATE_LIMIT_STORE_UNAVAILABLE", "message": "Request admission unavailable", "request_id": rid}},
                )
        else:
            # Keep operational probe endpoints available if the shared database is down.
            allowed = limiter.allow(client_ip)
        if not allowed:
            RATE_LIMIT_COUNTER.inc()
            ops_stats["rate_limited"] += 1
            return JSONResponse(
                status_code=429,
                headers={"X-Request-ID": rid, "Retry-After": "60"},
                content={"error": {"code": "RATE_LIMITED", "message": "Too many requests", "request_id": rid}, "detail": "Rate limit exceeded"},
            )
        t0 = time.perf_counter()
        response = await call_next(request)
        ms = (time.perf_counter() - t0) * 1000.0
        ops_stats["requests"] += 1
        ops_stats["latencies_ms"].append(ms)
        if response.status_code >= 400:
            ops_stats["errors"] += 1
        response.headers["X-Request-ID"] = rid
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if request.url.path.startswith("/v2/auth/"):
            response.headers["Cache-Control"] = "no-store"
        REQ_COUNTER.labels(request.url.path, str(response.status_code)).inc()
        REQ_LATENCY.labels(request.url.path).observe(ms / 1000.0)
        _logger_v2.info(json.dumps({"event": "http_v2", "request_id": rid, "method": request.method, "path": request.url.path, "status": response.status_code, "latency_ms": round(ms, 3)}))
        return response
    env_name = environment or os.environ.get("MACHINASENSE_ENV", "local")
    is_prod = env_name.lower() == "production"
    if is_prod:
        eff_secret = jwt_secret if jwt_secret is not None else os.environ.get("MACHINASENSE_JWT_SECRET", "")
        if len(eff_secret) < 32:
            raise RuntimeError("Production environment requires MACHINASENSE_JWT_SECRET of at least 32 characters")
    backend_kind, repo = PostgresPlatformRepository.select_backend(environment=env_name, db_path=db_path, dsn=dsn)
    if backend_kind == "postgres":
        repo.apply_migrations()
    diag_svc = DiagnosticService.from_default_registry(allow_unverified_empty=True)
    if diag_svc.active_model_id and hasattr(repo, "ensure_registry_state"):
        with contextlib.suppress(Exception):
            repo.ensure_registry_state(diag_svc.active_model_id)
        diag_svc.sync_active_from_store(repo)
    MODELS_LOADED_GAUGE.set(len(diag_svc.registry))
    QUEUE_DEPTH_GAUGE.set(0)
    pipe = TelemetryInferencePipeline(diagnostic_service=diag_svc, repo=repo)
    auth = JWTAuthService(
        secret_key=jwt_secret,
        oidc_issuer_url=os.environ.get("MACHINASENSE_OIDC_ISSUER"),
        revocation_store=repo,
    )
    gov = ModelGovernanceWorkflow(store=repo)
    twins: dict[tuple[str, str], DigitalTwinAsset] = {}

    do_seed = (not is_prod) if seed_demo_tenant is None else seed_demo_tenant
    if do_seed:
        repo.create_org("demo_org", "Demo Hydraulic Test-Rig Lab (Simulated Fleet)")
        demo_pw = demo_admin_password or os.environ.get("MACHINASENSE_DEMO_PASSWORD")
        if demo_pw and repo.get_user_by_username("demo_org", "demo_admin") is None:
            with contextlib.suppress(Exception):
                repo.create_user("demo_org", "demo_admin", demo_pw, "admin")
        repo.upsert_asset("demo_org", "hyd_rig_01", "hydraulic_test_rig", "Hydraulic Rig 01 (UCI 447 Profile)", location="Lab Bay A")
        repo.upsert_asset("demo_org", "turbofan_sim_01", "turbofan_engine", "Turbofan Engine FD001 (Simulated)", location="Virtual Bench")
        repo.register_device("demo_org", "gw_hyd_01", "hyd_rig_01", "mqtt")
        twins[("demo_org", "hyd_rig_01")] = build_hydraulic_rig_twin("demo_org", "hyd_rig_01")
        if not any(r["model_id"] == "cnn1d_uci447@1.1.0" for r in gov.list_records()):
            gov.register_candidate("cnn1d_uci447@1.1.0", "f87d7eb206559cfb91fdd52b76b403240a024ab8df69b7cfd419be3f3558efdb", {"macro_f1": 0.7616, "nll": 0.758})
            gov.mark_validated("cnn1d_uci447@1.1.0", reviewer="audit_v1")
            gov.approve_for_promotion("cnn1d_uci447@1.1.0", approver="audit_v1", role="admin")
            gov.promote("cnn1d_uci447@1.1.0", actor="audit_v1")
        gov.register_candidate("lr_baseline_uci447@1.1.0", "f87d7eb206559cfb91fdd52b76b403240a024ab8df69b7cfd419be3f3558efdb", {"macro_f1": 0.8737})
        if not repo.list_alerts("demo_org"):
            repo.create_alert("demo_org", "hyd_rig_01", "WATCH", "CALIBRATED_CONF_DROP", "Advisory: cycle-end valve confidence near threshold on demo replay.")
        if not repo.query_telemetry("demo_org", "hyd_rig_01", limit=1):
            for env in simulate_fleet_telemetry(FleetSimConfig(tenant_id="demo_org", n_assets=1, n_steps=20, seed=42, scenario="degradation_ramp")):
                repo.insert_telemetry_idempotent(env.model_copy(update={"asset_id": "hyd_rig_01"}))

    app.state.backend_kind = backend_kind
    app.state.repo = repo
    app.state.auth = auth
    app.state.governance = gov
    app.state.twins = twins
    app.state.diagnostic_service = diag_svc
    app.state.pipeline = pipe
    app.include_router(
        build_platform_router(
            repo=repo,
            auth=auth,
            governance=gov,
            twins=twins,
            diagnostic_service=diag_svc,
            pipeline=pipe,
            allow_demo_public_read=False,
        )
    )
    app.include_router(
        build_command_center_router(
            repo=repo,
            auth=auth,
            diagnostic_service=diag_svc,
            pipeline=pipe,
            demo_mutations_enabled=env_name.lower() == "local" and seed_demo_tenant is True and backend_kind == "sqlite",
        )
    )

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "version": "1.0.0-rc4",
            "backend_kind": backend_kind,
            "models_loaded": len(diag_svc.registry),
            "advisory_only": True,
            "actuation_enabled": False,
        }

    @app.get("/ready")
    def ready(response: Response) -> dict[str, Any]:
        ok = bool(repo.ping())
        if not ok:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            return {"status": "not_ready", "backend_kind": backend_kind, "advisory_only": True}
        return {"status": "ready", "backend_kind": backend_kind, "advisory_only": True, "actuation_enabled": False}

    @app.get("/metrics")
    def prometheus_metrics() -> Response:
        return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app


def create_platform_app_from_env() -> FastAPI:
    """ASGI ``--factory`` entrypoint for production containers (reads env vars strictly)."""
    env_name = os.environ.get("MACHINASENSE_ENV", "production")
    seed_flag = os.environ.get("MACHINASENSE_SEED_DEMO", "0").strip().lower() in {"1", "true", "yes"}
    # The one-command demo launchers explicitly opt into a dedicated database.
    # Refuse an inherited DSN before any demo seeding can touch PostgreSQL.
    local_demo = env_name.lower() == "local" and seed_flag
    if local_demo and os.environ.get("MACHINASENSE_DATABASE_URL"):
        raise RuntimeError("Local demo requires an isolated SQLite database; unset MACHINASENSE_DATABASE_URL")
    return create_platform_app(
        environment=env_name,
        db_path="artifacts/demo_v05.db" if local_demo else "artifacts/platform.db",
        seed_demo_tenant=seed_flag if env_name.lower() == "production" or local_demo else None,
    )
