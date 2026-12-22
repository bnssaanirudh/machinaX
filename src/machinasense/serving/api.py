"""Read-only FastAPI diagnostic service with security, RBAC, rate limits, and observability (C18, C46, C51, C88)."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import math
import time
from collections import Counter, defaultdict, deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import numpy as np
import torch
from fastapi import FastAPI, Header, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from machinasense.data.hydraulic_spec import HYDRAULIC_CHANNEL_ORDER, HYDRAULIC_CLASS_MAP
from machinasense.features.preprocess import ChannelScaler
from machinasense.models.cnn1d import CompactCNN1D
from machinasense.schemas import FORBIDDEN_LEAKAGE_KEYS
from machinasense.serving.diagnostic_service import (
    DiagnosticInputError,
    DiagnosticService,
    LoadedModelState,
    ModelUnavailableError,
    UnknownModelError,
)

logger = logging.getLogger("machinasense.api")

Role = Literal["viewer", "operator", "admin"]
_ROLE_ORDER = {"viewer": 1, "operator": 2, "admin": 3}


class DiagnoseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sample_id: str = Field(min_length=1, max_length=128)
    work_unit_id: str = Field(default="wu_anon", min_length=1, max_length=128)
    dataset_id: str = Field(default="uci_hydraulic_447")
    group_id: str = Field(default="live_stream", min_length=1, max_length=128)
    observed_until: float = Field(ge=0.0)
    channels: dict[str, list[float | None]]
    sampling_rates: dict[str, float]
    units: dict[str, str]
    masks: dict[str, list[bool]] | None = None
    model_id: str | None = None
    synthetic_or_demo: bool = False

    @field_validator("channels")
    @classmethod
    def check_no_leakage_and_size(cls, v: dict[str, list[float | None]]) -> dict[str, list[float | None]]:
        if not v:
            raise ValueError("channels must be non-empty")
        leak = set(v.keys()).intersection(FORBIDDEN_LEAKAGE_KEYS)
        if leak:
            raise ValueError(f"Forbidden target/metadata keys in request channels: {sorted(leak)}")
        for ch, vals in v.items():
            if len(vals) > 10000:
                raise ValueError(f"Channel '{ch}' exceeds max length 10000")
            for item in vals:
                if item is not None and not math.isfinite(item):
                    raise ValueError(f"Non-finite value (NaN/Inf) in channel '{ch}'; use null/mask for missingness")
        return v


class InMemoryRateLimiter:
    def __init__(self, max_requests: int = 120, window_s: float = 60.0) -> None:
        self.max_requests = max_requests
        self.window_s = window_s
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        dq = self._hits[key]
        while dq and (now - dq[0]) > self.window_s:
            dq.popleft()
        if len(dq) >= self.max_requests:
            return False
        dq.append(now)
        return True


def _utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _load_default_cnn_state(ckpt_path: Path, scaler_path: Path, model_id: str) -> LoadedModelState:
    model = CompactCNN1D(len(HYDRAULIC_CHANNEL_ORDER), HYDRAULIC_CLASS_MAP, hidden_dim=48, dropout=0.15)
    ckpt = torch.load(ckpt_path, map_location="cpu", weights_only=True)
    model.load_state_dict(ckpt["model_state"])
    scaler = ChannelScaler.from_dict(json.loads(scaler_path.read_text(encoding="utf-8")))
    m_hash = hashlib.sha256(ckpt_path.read_bytes()).hexdigest()
    return LoadedModelState(
        model_id=model_id,
        model_hash=m_hash,
        model=model,
        scaler=scaler,
        target_len=120,
    )


def create_app(
    *,
    models: dict[str, LoadedModelState] | None = None,
    auth_mode: Literal["local_only", "api_key_rbac"] = "local_only",
    api_tokens: dict[str, Role] | None = None,
    max_body_bytes: int = 2 * 1024 * 1024,
    rate_limit_per_min: int = 120,
    audit_store: Any | None = None,
) -> FastAPI:
    """Create the MachinaSense-X read-only operator-advisory FastAPI app."""
    app = FastAPI(
        title="MachinaSense-X Advisory Diagnostic API",
        version="0.1.0",
        description=(
            "Cycle-end operator-advisory diagnosis only. Abstains (UNKNOWN) on low quality or low confidence. "
            "Never issues commands to physical equipment."
        ),
    )
    diag_service = DiagnosticService(models)
    registry: dict[str, LoadedModelState] = diag_service.registry
    limiter = InMemoryRateLimiter(max_requests=rate_limit_per_min, window_s=60.0)
    telemetry: dict[str, Any] = {
        "requests_total": 0,
        "requests_by_endpoint": Counter(),
        "abstain_reasons": Counter(),
        "latencies_ms": deque(maxlen=500),
        "errors_total": 0,
        "auth_mode": auth_mode,
        "last_quality_mean_valid": None,
    }
    app.state.telemetry = telemetry
    app.state.registry = registry
    app.state.diagnostic_service = diag_service

    @app.exception_handler(RequestValidationError)
    async def sanitized_validation_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        # Never echo raw non-finite floats (NaN/Inf) into JSON error bodies (prevents 500 ValueError)
        safe_errors = [
            {
                "loc": list(err.get("loc", ())),
                "msg": str(err.get("msg", "Validation error")),
                "type": str(err.get("type", "value_error")),
            }
            for err in exc.errors()
        ]
        telemetry["errors_total"] += 1
        return JSONResponse(status_code=422, content={"detail": safe_errors})

    def _verify_auth(x_api_key: str | None, required: Role) -> Role:
        if auth_mode == "local_only":
            return "admin"
        if not x_api_key or not api_tokens:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing or invalid API key")
        matched_role: Role | None = None
        for tok, role in api_tokens.items():
            if hmac.compare_digest(x_api_key, tok):
                matched_role = role
                break
        if matched_role is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid API key")
        if _ROLE_ORDER[matched_role] < _ROLE_ORDER[required]:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Requires role '{required}'")
        return matched_role

    @app.middleware("http")
    async def security_and_observability(request: Request, call_next):
        cl = request.headers.get("content-length")
        if cl and int(cl) > max_body_bytes:
            telemetry["errors_total"] += 1
            from fastapi.responses import JSONResponse

            return JSONResponse(status_code=413, content={"detail": "Request payload too large"})
        client_key = request.client.host if request.client else "unknown"
        if not limiter.allow(client_key):
            telemetry["errors_total"] += 1
            from fastapi.responses import JSONResponse

            return JSONResponse(status_code=429, content={"detail": "Rate limit exceeded"})
        t0 = time.perf_counter()
        response = await call_next(request)
        ms = (time.perf_counter() - t0) * 1000.0
        telemetry["requests_total"] += 1
        telemetry["requests_by_endpoint"][request.url.path] += 1
        telemetry["latencies_ms"].append(ms)
        logger.info(
            json.dumps(
                {
                    "event": "http_request",
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "latency_ms": round(ms, 3),
                }
            )
        )
        return response

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "machinasense-x",
            "auth_mode": auth_mode,
            "advisory_only": True,
            "actuation_enabled": False,
            "models_loaded": len(registry),
        }

    @app.get("/ready")
    def ready() -> dict[str, Any]:
        if not registry:
            raise HTTPException(status_code=503, detail="No models loaded")
        return {"status": "ready", "models": sorted(registry.keys())}

    @app.get("/v1/models")
    def list_models(x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
        _verify_auth(x_api_key, "viewer")
        return {"auth_mode": auth_mode, "models": diag_service.list_models()}

    @app.get("/v1/metrics")
    def metrics(x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
        _verify_auth(x_api_key, "viewer")
        lats = list(telemetry["latencies_ms"])
        return {
            "requests_total": telemetry["requests_total"],
            "errors_total": telemetry["errors_total"],
            "requests_by_endpoint": dict(telemetry["requests_by_endpoint"]),
            "abstain_reasons": dict(telemetry["abstain_reasons"]),
            "latency_p50_ms": float(np.percentile(lats, 50)) if lats else None,
            "latency_p95_ms": float(np.percentile(lats, 95)) if lats else None,
            "last_quality_mean_valid": telemetry["last_quality_mean_valid"],
            "raw_payload_exposed": False,
        }

    @app.post("/v1/diagnose")
    def diagnose(
        req: DiagnoseRequest,
        x_api_key: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _verify_auth(x_api_key, "operator")
        try:
            rec, extra = diag_service.diagnose(
                sample_id=req.sample_id,
                work_unit_id=req.work_unit_id,
                dataset_id=req.dataset_id,
                group_id=req.group_id,
                observed_until=req.observed_until,
                channels=req.channels,
                masks=req.masks,
                model_id=req.model_id,
                synthetic_or_demo=req.synthetic_or_demo,
                auth_mode=auth_mode,
            )
        except ModelUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except UnknownModelError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except DiagnosticInputError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        telemetry["last_quality_mean_valid"] = extra["quality_summary"]["mean_valid_fraction"]
        if rec.abstain and not rec.quality.get("all_missing"):
            for rc in rec.reason_codes:
                telemetry["abstain_reasons"][rc] += 1

        if audit_store is not None:
            try:
                audit_store.record_prediction(rec)
            except Exception as exc:
                logger.warning("Audit store insert failed: %s", exc)

        return rec.model_dump(mode="json")

    return app
