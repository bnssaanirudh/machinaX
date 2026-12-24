"""Production contract tests for F01-F05: /ready probe, fail-closed prod factory, Compose/K8s/Dockerfile & register scope."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from machinasense.serving.platform_api import create_platform_app, create_platform_app_from_env


def test_platform_ready_and_health_reflect_backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_platform_app(
        db_path=tmp_path / "f02.db",
        jwt_secret="f02-ephemeral-test-secret-32bytes-minimum!",
        seed_demo_tenant=False,
    )
    client = TestClient(app)
    h = client.get("/health")
    assert h.status_code == 200
    hb = h.json()
    assert hb["version"] == "1.0.0-rc4" and hb["backend_kind"] == "sqlite" and hb["actuation_enabled"] is False

    r_ok = client.get("/ready")
    assert r_ok.status_code == 200 and r_ok.json()["status"] == "ready"

    # Simulate database outage: /ready must fail closed with HTTP 503
    monkeypatch.setattr(app.state.repo, "ping", lambda: False)
    r_bad = client.get("/ready")
    assert r_bad.status_code == 503 and r_bad.json()["status"] == "not_ready"
    app.state.repo.close()


def test_production_env_factory_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MACHINASENSE_ENV", "production")
    monkeypatch.delenv("MACHINASENSE_DATABASE_URL", raising=False)
    monkeypatch.setenv("MACHINASENSE_JWT_SECRET", "short-secret")
    with pytest.raises(RuntimeError, match="at least 32 characters"):
        create_platform_app_from_env()

    monkeypatch.setenv("MACHINASENSE_JWT_SECRET", "x" * 40)
    with pytest.raises(RuntimeError, match="MACHINASENSE_DATABASE_URL"):
        create_platform_app_from_env()


def test_prod_compose_k8s_and_dockerfile_wire_v2_platform() -> None:
    dockerfile = Path("Dockerfile").read_text(encoding="utf-8")
    for pkg in ("psycopg[binary]", "prometheus-client", "PyJWT", "cryptography", "COPY migrations"):
        assert pkg in dockerfile, f"Missing {pkg} in Dockerfile"

    compose = yaml.safe_load(Path("infra/docker-compose.prod.yml").read_text(encoding="utf-8"))
    svcs: dict[str, Any] = compose["services"]
    assert svcs["postgres"]["image"] == "timescale/timescaledb:2.17.2-pg16"
    assert "platform_api:create_platform_app_from_env" in " ".join(svcs["api"]["command"])
    assert svcs["api"]["environment"]["MACHINASENSE_ENV"] == "production"
    assert "/ready" in " ".join(svcs["api"]["healthcheck"]["test"])
    assert any("passwords.txt" in v for v in svcs["mosquitto"]["volumes"])

    k8s_docs = list(yaml.safe_load_all(Path("infra/k8s/api-deployment.yaml").read_text(encoding="utf-8")))
    dep = next(d for d in k8s_docs if d and d["kind"] == "Deployment")
    c = dep["spec"]["template"]["spec"]["containers"][0]
    assert "platform_api:create_platform_app_from_env" in " ".join(c["command"])
    assert c["readinessProbe"]["httpGet"]["path"] == "/ready"
    assert c["securityContext"]["allowPrivilegeEscalation"] is False
    assert "ALL" in c["securityContext"]["capabilities"]["drop"]
    env_names = {e["name"] for e in c["env"]}
    assert {"MACHINASENSE_ENV", "MACHINASENSE_DATABASE_URL", "MACHINASENSE_JWT_SECRET"}.issubset(env_names)


def test_register_four_scopes_and_no_stale_docker_desktop_blockers() -> None:
    reg = json.loads(Path("docs/task_register.json").read_text(encoding="utf-8"))
    tasks = reg["tasks"]
    assert len(tasks) in (150, 160, 170, 180, 200, 210, 220, 228)
    c60 = [t for t in tasks if int(t["id"][1:]) <= 60]
    c100 = [t for t in tasks if int(t["id"][1:]) <= 100]
    c_ext = [t for t in tasks if 100 < int(t["id"][1:]) <= 150]
    assert len(c60) == 60 and len(c100) == 100 and len(c_ext) == 50
    assert Counter(t["status"] for t in c60)["DONE"] == 60

    by_id = {t["id"]: t for t in tasks}
    for tid in ("C103", "C131", "C132"):
        assert by_id[tid]["status"] == "DONE", f"{tid} regression!"
    for tid in ("C82", "C90", "C100", "C150"):
        lim_text = " ".join(by_id[tid].get("limitations") or []).lower()
        assert "docker desktop" not in lim_text, f"Stale Docker Desktop blocker on {tid}: {lim_text}"
        assert "live pg/mosquitto containers" not in lim_text, f"Stale PG/Mosquitto blocker on {tid}: {lim_text}"
