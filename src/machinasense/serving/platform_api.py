"""Enterprise multi-tenant v2 FastAPI router with JWT auth, RBAC, Prometheus & digital twin (C134-C136, C144-C147)."""

from __future__ import annotations

import contextlib
import json
import os
import time
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, FastAPI, Header, HTTPException, Query, Response, status
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel, ConfigDict, Field

from machinasense.digital_twin.asset_twin import DigitalTwinAsset, build_hydraulic_rig_twin
from machinasense.digital_twin.fleet_simulator import (
    FleetSimConfig,
    ScenarioMode,
    simulate_fleet_telemetry,
)
from machinasense.governance.lifecycle import ModelGovernanceWorkflow
from machinasense.integrations.cmms import build_cmms_advisory_export
from machinasense.schemas_v2 import TelemetryEnvelopeV2
from machinasense.serving.auth import ROLE_RANK, AuthClaims, JWTAuthService, verify_password
from machinasense.storage.repository import PlatformRepository

REQ_COUNTER = Counter("machinasense_v2_requests_total", "Total v2 API requests", ["endpoint", "status"])
REQ_LATENCY = Histogram("machinasense_v2_request_latency_seconds", "v2 API request latency", ["endpoint"])
ALERT_COUNTER = Counter("machinasense_v2_alerts_created_total", "Advisory alerts created", ["severity"])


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


def _read_json_if_exists(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def build_platform_router(
    *,
    repo: PlatformRepository,
    auth: JWTAuthService,
    governance: ModelGovernanceWorkflow,
    twins: dict[tuple[str, str], DigitalTwinAsset],
    allow_demo_public_read: bool = False,
) -> APIRouter:
    router = APIRouter(prefix="/v2", tags=["platform-v2"])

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
        inserted = repo.insert_telemetry_idempotent(env)
        return {"accepted": True, "duplicate": not inserted, "event_key": env.event_key()}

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
        updated = repo.update_alert(claims.tenant_id, alert_id, state=req.state, assignee=req.assignee, review_note=req.review_note)
        if updated is None:
            raise HTTPException(status_code=404, detail="Alert not found in tenant scope")
        return updated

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
        tw = twins.get((claims.tenant_id, asset_id))
        if tw is None:
            raise HTTPException(status_code=404, detail="Digital twin not found in tenant scope")
        return tw.snapshot()

    @router.post("/digital-twin/{asset_id}/simulate")
    def sim_twin(asset_id: str, req: SimulateTwinRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "viewer")
        tw = twins.get((claims.tenant_id, asset_id))
        if tw is None:
            raise HTTPException(status_code=404, detail="Digital twin not found in tenant scope")
        return tw.simulate_operating_condition(
            load_factor=req.load_factor,
            ambient_temp_delta_c=req.ambient_temp_delta_c,
            sensor_dropout_ratio=req.sensor_dropout_ratio,
        )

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

    @router.post("/governance/models/transition")
    def gov_transition(req: GovernancePromoteRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        claims = _require(authorization, "reliability_engineer")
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
            "registry_bundle": _read_json_if_exists(Path("artifacts/registry/bundles/cnn1d_uci447__1.1.0/bundle.json")),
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
) -> FastAPI:
    """Create full standalone v2 platform FastAPI app with CORS & Prometheus /metrics.

    In ``environment='production'``, missing ``MACHINASENSE_DATABASE_URL`` fails closed
    (refuses silent SQLite fallback) and ``seed_demo_tenant`` defaults to ``False``.
    """
    from machinasense.storage.pg_repository import PostgresPlatformRepository

    app = FastAPI(title="MachinaSense-X Industrial Intelligence Platform", version="0.3.0-rc1")
    origins = os.environ.get("MACHINASENSE_CORS_ORIGINS", "http://127.0.0.1:5173,http://localhost:5173").split(",")
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
    env_name = environment or os.environ.get("MACHINASENSE_ENV", "local")
    is_prod = env_name.lower() == "production"
    if is_prod:
        eff_secret = jwt_secret if jwt_secret is not None else os.environ.get("MACHINASENSE_JWT_SECRET", "")
        if len(eff_secret) < 32:
            raise RuntimeError("Production environment requires MACHINASENSE_JWT_SECRET of at least 32 characters")
    backend_kind, repo = PostgresPlatformRepository.select_backend(environment=env_name, db_path=db_path, dsn=dsn)
    if backend_kind == "postgres":
        repo.apply_migrations()
    auth = JWTAuthService(secret_key=jwt_secret, oidc_issuer_url=os.environ.get("MACHINASENSE_OIDC_ISSUER"))
    gov = ModelGovernanceWorkflow()
    twins: dict[tuple[str, str], DigitalTwinAsset] = {}

    do_seed = (not is_prod) if seed_demo_tenant is None else seed_demo_tenant
    if do_seed:
        repo.create_org("demo_org", "Demo Hydraulic Test-Rig Lab (Simulated Fleet)")
        demo_pw = demo_admin_password or os.environ.get("MACHINASENSE_DEMO_PASSWORD")
        if demo_pw and repo.get_user_by_username("demo_org", "demo_admin") is None:
            repo.create_user("demo_org", "demo_admin", demo_pw, "admin")
        repo.upsert_asset("demo_org", "hyd_rig_01", "hydraulic_test_rig", "Hydraulic Rig 01 (UCI 447 Profile)", location="Lab Bay A")
        repo.upsert_asset("demo_org", "turbofan_sim_01", "turbofan_engine", "Turbofan Engine FD001 (Simulated)", location="Virtual Bench")
        repo.register_device("demo_org", "gw_hyd_01", "hyd_rig_01", "mqtt")
        twins[("demo_org", "hyd_rig_01")] = build_hydraulic_rig_twin("demo_org", "hyd_rig_01")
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
    app.include_router(build_platform_router(repo=repo, auth=auth, governance=gov, twins=twins, allow_demo_public_read=False))

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "version": "0.3.0-rc1",
            "backend_kind": backend_kind,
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
    return create_platform_app(
        environment=env_name,
        seed_demo_tenant=seed_flag if env_name.lower() == "production" else None,
    )
