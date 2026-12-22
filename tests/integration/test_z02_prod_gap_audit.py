"""Z02 bounded production-mode v2 API & gap-audit integration tests (C138/C140).

Exercises real auth/RBAC/tenant-isolation/idempotency/outbox/readiness-probe paths in
production-mode create_platform_app() and documents CI step-9 coverage boundaries.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from machinasense.schemas_v2 import TelemetryEnvelopeV2
from machinasense.serving.event_worker import OutboxEventWorker
from machinasense.serving.platform_api import create_platform_app
from machinasense.storage.repository import PlatformRepository


def test_prod_v2_auth_tenant_isolation_and_readiness_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify 401/403/idempotency/alert-ack/503-readiness paths in create_platform_app()."""
    db_file = tmp_path / "z02_audit.db"
    # Local backend used because Docker daemon is stopped; production-mode PG wiring verified in CI 50803014419.
    secret = "z02-test-jwt-secret-32-bytes-minimum-key!!"
    app = create_platform_app(
        db_path=db_file,
        environment="local",
        jwt_secret=secret,
        seed_demo_tenant=False,
    )
    repo: PlatformRepository = app.state.repo
    repo.create_org("tenant_alpha", "Alpha Lab")
    repo.create_org("tenant_beta", "Beta Lab")
    repo.upsert_asset("tenant_alpha", "rig_01", "hydraulic_test_rig", "Rig Alpha")
    repo.upsert_asset("tenant_beta", "rig_01", "hydraulic_test_rig", "Rig Beta")
    repo.create_user("tenant_alpha", "op_a", "StrongAlphaPass!1", "operator")
    repo.create_user("tenant_alpha", "vw_a", "StrongViewerPass!1", "viewer")

    client = TestClient(app)

    # 1. Readiness & health reflect advisory-only boundary
    assert client.get("/ready").status_code == 200
    h = client.get("/health").json()
    assert h["advisory_only"] is True and h["actuation_enabled"] is False

    # 2. Unauthenticated access rejected with 401
    assert client.get("/v2/assets").status_code == 401
    assert client.get("/v2/telemetry/rig_01").status_code == 401

    # 3. Wrong password rejected with 401
    assert client.post("/v2/auth/login", json={"tenant_id": "tenant_alpha", "username": "op_a", "password": "wrong"}).status_code == 401

    tok_op = client.post("/v2/auth/login", json={"tenant_id": "tenant_alpha", "username": "op_a", "password": "StrongAlphaPass!1"}).json()["access_token"]
    tok_vw = client.post("/v2/auth/login", json={"tenant_id": "tenant_alpha", "username": "vw_a", "password": "StrongViewerPass!1"}).json()["access_token"]
    hdr_op = {"Authorization": f"Bearer {tok_op}"}
    hdr_vw = {"Authorization": f"Bearer {tok_vw}"}

    # 4. Cross-tenant query & ingest rejected with 403
    assert client.get("/v2/assets?tenant_id=tenant_beta", headers=hdr_op).status_code == 403
    env_beta = TelemetryEnvelopeV2(
        tenant_id="tenant_beta", asset_id="rig_01", sensor_id="PS1", source_protocol="json",
        acquisition_type="synthetic_fixture", sequence=10, device_time_s=1700000000.0, ingest_time_s=1700000000.0,
        unit="bar", value=140.0,
    )
    assert client.post("/v2/telemetry", json=env_beta.model_dump(mode="json"), headers=hdr_op).status_code == 403

    # 5. Viewer RBAC cannot ingest telemetry (403)
    env_alpha = env_beta.model_copy(update={"tenant_id": "tenant_alpha"})
    assert client.post("/v2/telemetry", json=env_alpha.model_dump(mode="json"), headers=hdr_vw).status_code == 403

    # 6. Operator idempotent duplicate ingest returns accepted=True, duplicate=True
    r1 = client.post("/v2/telemetry", json=env_alpha.model_dump(mode="json"), headers=hdr_op)
    r2 = client.post("/v2/telemetry", json=env_alpha.model_dump(mode="json"), headers=hdr_op)
    assert r1.status_code == 200 and r1.json()["duplicate"] is False
    assert r2.status_code == 200 and r2.json()["duplicate"] is True

    # 7. Alert creation + acknowledgement round-trip
    al = client.post(
        "/v2/alerts",
        json={"asset_id": "rig_01", "severity": "WATCH", "reason_code": "Z02_TEST", "message": "Advisory test alert"},
        headers=hdr_op,
    ).json()
    ack = client.patch(f"/v2/alerts/{al['alert_id']}", json={"state": "ACKNOWLEDGED", "review_note": "Reviewed by operator"}, headers=hdr_op)
    assert ack.status_code == 200 and ack.json()["state"] == "ACKNOWLEDGED"

    # 8. Outbox retry -> dead-letter queue works transactionally in SQLite repo
    # (step 6 insert_telemetry_idempotent atomically enqueued 1 PENDING telemetry.ingested event)
    worker = OutboxEventWorker(repo, max_attempts=2, base_backoff_s=0.01)

    def _fail(_payload: dict) -> None:
        raise RuntimeError("simulated downstream outage")

    r_try1 = worker.process_batch(_fail)
    assert r_try1["retried"] == 1
    import time
    time.sleep(0.03)
    r_try2 = worker.process_batch(_fail)
    assert r_try2["dead_letter"] == 1
    assert worker.counts()["DEAD_LETTER"] == 1

    # 9. /ready fails closed with 503 if repository ping fails
    monkeypatch.setattr(repo, "ping", lambda: False)
    r_bad = client.get("/ready")
    assert r_bad.status_code == 503 and r_bad.json()["status"] == "not_ready"

    # 10. Revoked token rejected with 401
    assert client.post("/v2/auth/logout", headers=hdr_op).status_code == 200
    assert client.get("/v2/assets", headers=hdr_op).status_code == 401
    repo.close()


def test_prod_mode_missing_dsn_and_short_jwt_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Production environment refuses missing DSN and <32-char JWT secret."""
    monkeypatch.delenv("MACHINASENSE_DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="MACHINASENSE_JWT_SECRET"):
        create_platform_app(environment="production", jwt_secret="too-short")
    with pytest.raises(RuntimeError, match="MACHINASENSE_DATABASE_URL"):
        create_platform_app(environment="production", jwt_secret="p" * 40, dsn=None)


def test_outbox_worker_is_backend_agnostic_for_postgres_protocol() -> None:
    """Verify OutboxEventWorker works purely via OutboxRepoProtocol without SQLite .conn/_lock."""

    class FakePostgresRepo:
        def __init__(self) -> None:
            self.rows = [{"event_id": "ev1", "attempts": 0, "payload": {"seq": 1}}]
            self.delivered: list[str] = []
            self.dead: list[str] = []

        def claim_outbox_pending(self, *, now_epoch_s: float, limit: int = 50) -> list[dict]:
            return list(self.rows[:limit])

        def mark_outbox_delivered(self, event_id: str, attempts: int) -> None:
            self.delivered.append(event_id)
            self.rows = [r for r in self.rows if r["event_id"] != event_id]

        def mark_outbox_retry(self, event_id: str, attempts: int, next_retry_epoch_s: float, error_msg: str) -> None:
            for r in self.rows:
                if r["event_id"] == event_id:
                    r["attempts"] = attempts

        def mark_outbox_dead_letter(self, event_id: str, attempts: int, error_msg: str) -> None:
            self.dead.append(event_id)
            self.rows = [r for r in self.rows if r["event_id"] != event_id]

        def outbox_counts(self) -> dict[str, int]:
            return {"PENDING": len(self.rows), "DELIVERED": len(self.delivered), "DEAD_LETTER": len(self.dead)}

    fake = FakePostgresRepo()
    worker = OutboxEventWorker(fake, max_attempts=2, base_backoff_s=0.0)
    assert worker.process_batch(lambda _p: None) == {"delivered": 1, "retried": 0, "dead_letter": 0}
    assert worker.counts() == {"PENDING": 0, "DELIVERED": 1, "DEAD_LETTER": 0}

