"""Strictly read-only OPC-UA adapter with node allowlist, TLS/cert policy, and reconnect logic (C104).

Safety invariant: NEVER exposes write_value, call_method, or PLC command APIs.
Requires optional ``asyncua`` package for live TCP sessions.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any

from machinasense.replay.industrial_gateway import IndustrialGateway
from machinasense.schemas import VALID_UNITS
from machinasense.schemas_v2 import TelemetryEnvelopeV2


class OPCUAContractError(ValueError):
    """Raised when OPC-UA config, node ID, or payload violates read-only safety contracts."""


@dataclass(frozen=True)
class OPCUAAdapterConfig:
    endpoint_url: str
    allowed_node_ids: tuple[str, ...]
    node_sensor_map: dict[str, tuple[str, str, str]] = field(default_factory=dict)  # node_id -> (asset, sensor, unit)
    security_policy: str = "Basic256Sha256_SignAndEncrypt"
    application_uri: str = "urn:machinasense:client"
    client_cert_path: str | None = None
    client_key_path: str | None = None
    server_cert_path: str | None = None
    local_loopback_test: bool = False
    publishing_interval_ms: int = 500
    max_reconnect_attempts: int = 3

    def validate(self) -> None:
        if not self.endpoint_url.startswith("opc.tcp://"):
            raise OPCUAContractError("endpoint_url must start with opc.tcp://")
        if not self.allowed_node_ids:
            raise OPCUAContractError("allowed_node_ids must be non-empty")
        for nid in self.allowed_node_ids:
            if nid not in self.node_sensor_map:
                raise OPCUAContractError(f"Node '{nid}' missing from node_sensor_map")
            _, _, unit = self.node_sensor_map[nid]
            if unit not in VALID_UNITS:
                raise OPCUAContractError(f"Unsupported engineering unit '{unit}' for node '{nid}'")
        if not self.local_loopback_test:
            if self.security_policy in {"None", ""}:
                raise OPCUAContractError("Encrypted security_policy required outside local_loopback_test")
            if not self.client_cert_path or not self.client_key_path or not self.server_cert_path:
                raise OPCUAContractError("Client cert/key and pinned server_cert_path required outside loopback")
        else:
            host = self.endpoint_url.split("://", 1)[1].split("/", 1)[0].split(":", 1)[0]
            if host not in {"127.0.0.1", "localhost"}:
                raise OPCUAContractError("local_loopback_test=True allowed strictly on loopback host")


class ReadOnlyOPCUAAdapter:
    """Allowlisted, strictly read-only OPC-UA subscriber feeding IndustrialGateway."""

    def __init__(
        self,
        config: OPCUAAdapterConfig,
        gateway: IndustrialGateway,
        *,
        tenant_id: str = "default",
        source_name: str = "opcua-ro",
    ) -> None:
        config.validate()
        self.config = config
        self.gateway = gateway
        self.tenant_id = tenant_id
        self.source_name = source_name
        self._seq: dict[str, int] = {}
        self.accepted_count = 0
        self.rejected_count = 0

    def write_value(self, *_args: Any, **_kwargs: Any) -> None:
        raise PermissionError("ReadOnlyOPCUAAdapter forbids write_value/command/actuation calls")

    def call_method(self, *_args: Any, **_kwargs: Any) -> None:
        raise PermissionError("ReadOnlyOPCUAAdapter forbids call_method/command/actuation calls")

    def ingest_node_sample(self, node_id: str, value: Any, *, device_time_s: float | None = None) -> str:
        if node_id not in self.config.allowed_node_ids:
            self.rejected_count += 1
            raise OPCUAContractError(f"Node '{node_id}' is not in allowed_node_ids")
        if isinstance(value, bool):
            self.rejected_count += 1
            raise OPCUAContractError("Boolean node value rejected for numeric sensor")
        val_f: float | None = None if value is None else float(value)
        if val_f is not None and not math.isfinite(val_f):
            self.rejected_count += 1
            raise OPCUAContractError("Non-finite float rejected")
        asset_id, sensor_id, unit = self.config.node_sensor_map[node_id]
        seq = self._seq.get(node_id, 0) + 1
        self._seq[node_id] = seq
        now_s = time.time()
        dt_s = now_s if device_time_s is None else float(device_time_s)
        env = TelemetryEnvelopeV2(
            tenant_id=self.tenant_id,
            asset_id=asset_id,
            sensor_id=sensor_id,
            source_protocol="opcua",
            acquisition_type="simulated_opcua" if self.config.local_loopback_test else "real_field_device",
            sequence=seq,
            device_time_s=max(0.0, dt_s),
            ingest_time_s=max(0.0, now_s),
            unit=unit,
            value=val_f,
            quality_flags=("MISSING_VALUE",) if val_f is None else (),
            metadata={"node_id": node_id},
        )
        res = self.gateway.ingest(env)
        self.accepted_count += 1
        return res

    async def read_once_and_subscribe(self, *, duration_s: float = 1.0) -> dict[str, Any]:
        """Connect read-only using asyncua, verify session security, read & subscribe briefly."""
        from asyncua import Client

        samples = 0
        reconnects = 0
        last_err = ""
        adapter_ref = self

        class _SubHandler:
            def datachange_notification(self, node: Any, val: Any, data: Any) -> None:
                nonlocal samples
                nid = node.nodeid.to_string()
                src_ts = getattr(getattr(data, "monitored_item", None), "Value", None)
                ts_dt = getattr(src_ts, "SourceTimestamp", None)
                dt_s = ts_dt.timestamp() if ts_dt is not None else time.time()
                try:
                    adapter_ref.ingest_node_sample(nid, val, device_time_s=dt_s)
                    samples += 1
                except Exception:
                    adapter_ref.rejected_count += 1

        for attempt in range(self.config.max_reconnect_attempts):
            try:
                client = Client(url=self.config.endpoint_url)
                if not self.config.local_loopback_test:
                    client.application_uri = self.config.application_uri
                    # asyncua expects "Policy,Mode,client_cert,client_key,server_cert"
                    policy_mode = self.config.security_policy.replace("_", ",", 1)
                    await client.set_security_string(
                        f"{policy_mode},{self.config.client_cert_path},{self.config.client_key_path},{self.config.server_cert_path}"
                    )
                async with client:
                    self.gateway.register_connection(
                        self.source_name, protocol="opcua", connected=True, detail=f"attempt={attempt + 1}"
                    )
                    nodes = [client.get_node(nid) for nid in self.config.allowed_node_ids]
                    for nid, node in zip(self.config.allowed_node_ids, nodes, strict=True):
                        val = await node.read_value()
                        self.ingest_node_sample(nid, val)
                        samples += 1
                    sub = await client.create_subscription(self.config.publishing_interval_ms, _SubHandler())
                    handles = await sub.subscribe_data_change(nodes)
                    import asyncio

                    await asyncio.sleep(duration_s)
                    await sub.unsubscribe(handles)
                    await sub.delete()
                return {
                    "connected": True,
                    "samples_ingested": samples,
                    "reconnects": reconnects,
                    "read_only": True,
                }
            except Exception as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                reconnects += 1
                self.gateway.register_connection(self.source_name, protocol="opcua", connected=False, detail=last_err)
        return {
            "connected": False,
            "samples_ingested": samples,
            "reconnects": reconnects,
            "error": last_err,
            "read_only": True,
        }
