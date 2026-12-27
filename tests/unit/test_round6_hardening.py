"""Round 6 hardening tests: PostgresPlatformRepository, infra YAML/SQL validation, and AdaptiveFusionV2."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import torch
import yaml

from machinasense.models.adaptive_reliability import AdaptiveSensorReliabilityFusionV2
from machinasense.schemas_v2 import TelemetryEnvelopeV2
from machinasense.storage.pg_repository import PostgresPlatformRepository, load_postgres_migrations


class _FakeCursor:
    def __init__(self, log: list[tuple[str, Any]]) -> None:
        self.log = log
        self.description: list[tuple[str]] = [("tenant_id",), ("asset_id",), ("asset_type",), ("display_name",), ("location",), ("status",)]
        self.rowcount = 1

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *_a: Any) -> None:
        pass

    def execute(self, sql: str, params: Any = None) -> None:
        self.log.append((sql.strip(), params))

    def fetchall(self) -> list[tuple[Any, ...]]:
        return [("org_a", "rig_1", "hydraulic_test_rig", "Rig 1", "Bay A", "NORMAL")]


class _FakeConn:
    def __init__(self) -> None:
        self.log: list[tuple[str, Any]] = []
        self.commits = 0
        self.closed = False

    def cursor(self) -> _FakeCursor:
        return _FakeCursor(self.log)

    def commit(self) -> None:
        self.commits += 1

    def close(self) -> None:
        self.closed = True


def test_postgres_repository_migrations_and_tenant_scoping() -> None:
    migs = load_postgres_migrations()
    assert len(migs) == 10
    assert [m[1] for m in migs] == ["001_core.sql", "002_timeseries.sql", "003_diagnostics.sql", "004_reliability_lab.sql", "005_v05_platform.sql", "006_v1_indexes.sql", "007_v1_rc3_distributed.sql", "008_v1_rc4_fencing.sql", "009_durable_stream_events.sql", "010_demo_sessions.sql"]
    assert "tenant_id" in migs[0][2] and "timescaledb" in migs[1][2] and "telemetry_1m_summary" in migs[1][2]
    assert "diagnostics" in migs[2][2] and "alert_audit_log" in migs[2][2]

    conn = _FakeConn()
    repo = PostgresPlatformRepository(conn=conn)
    applied = repo.apply_migrations()
    assert applied == ["001_core.sql", "002_timeseries.sql", "003_diagnostics.sql", "004_reliability_lab.sql", "005_v05_platform.sql", "006_v1_indexes.sql", "007_v1_rc3_distributed.sql", "008_v1_rc4_fencing.sql", "009_durable_stream_events.sql", "010_demo_sessions.sql"]
    assert conn.commits == 1

    assets = repo.list_assets("org_a")
    assert assets[0]["asset_id"] == "rig_1"
    assert "WHERE tenant_id = %s" in conn.log[-1][0] and conn.log[-1][1] == ("org_a",)

    env = TelemetryEnvelopeV2(
        tenant_id="org_a", asset_id="rig_1", sensor_id="PS1", source_protocol="mqtt",
        acquisition_type="simulated_mqtt", sequence=1, device_time_s=1.0, ingest_time_s=1.1, unit="bar", value=160.0,
    )
    assert repo.insert_telemetry_idempotent(env) is True
    assert any("to_timestamp(%s)" in s and "ingest_time" in s for s, _ in conn.log)
    assert any("outbox_events" in s for s, _ in conn.log)
    assert "pg_dump" in PostgresPlatformRepository.pg_dump_command(dsn="postgresql://u:p@h/db")[0]
    assert "$MACHINASENSE" not in " ".join(PostgresPlatformRepository.pg_dump_command(dsn="postgresql://u:p@h/db"))
    assert "pg_restore" in PostgresPlatformRepository.pg_restore_command(dsn="postgresql://u:p@h/db")[0]
    assert "--clean" in PostgresPlatformRepository.pg_restore_command(dsn="postgresql://u:p@h/db")
    assert "--clean" not in PostgresPlatformRepository.pg_restore_command(dsn="postgresql://u:p@h/db", clean=False)
    import pytest
    with pytest.raises(RuntimeError, match="Production environment requires MACHINASENSE_DATABASE_URL"):
        PostgresPlatformRepository.select_backend(environment="production", dsn="")
    repo.close()
    assert conn.closed is True


def test_infra_yaml_and_k8s_manifests_valid() -> None:
    for p in (
        Path("infra/docker-compose.industrial.yml"),
        Path("infra/docker-compose.prod.yml"),
        Path("infra/observability/prometheus.yml"),
        Path("infra/staging/staging_manifest.yaml"),
    ):
        d = yaml.safe_load(p.read_text(encoding="utf-8"))
        assert isinstance(d, dict) and d

    docs = list(yaml.safe_load_all(Path("infra/k8s/api-deployment.yaml").read_text(encoding="utf-8")))
    kinds = {d["kind"] for d in docs if d}
    assert {"Deployment", "Service", "HorizontalPodAutoscaler"}.issubset(kinds)
    dep = next(d for d in docs if d["kind"] == "Deployment")
    assert dep["spec"]["template"]["spec"]["securityContext"]["runAsNonRoot"] is True


def test_adaptive_fusion_v2_spike_stability_and_all_missing() -> None:
    cmap = {"cooler": ["3", "20", "100"], "valve": ["73", "100"]}
    mdl = AdaptiveSensorReliabilityFusionV2(17, cmap).eval()
    x = torch.randn(3, 17, 120)
    x[0, 2, 10] = 1000.0  # extreme spike outlier
    m = torch.ones(3, 17, 120, dtype=torch.bool)
    q = torch.ones(3, 17, 6)
    lg, info = mdl(x, m, q)
    assert torch.isfinite(lg["cooler"]).all() and torch.isfinite(lg["valve"]).all()
    assert not info["all_missing"].any()

    _, miss = mdl(torch.zeros_like(x), torch.zeros_like(m), torch.zeros_like(q))
    assert miss["all_missing"].all()
    assert torch.allclose(miss["mean_entropy_uncertainty"], torch.ones(3))

