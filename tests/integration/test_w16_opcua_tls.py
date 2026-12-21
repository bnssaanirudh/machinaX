"""W16/W17 tests: ephemeral X.509 OPC-UA security policy & gateway reconciliation manifest."""

from __future__ import annotations

import asyncio
import datetime
import json
import socket
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from machinasense.replay.industrial_gateway import IndustrialGateway
from machinasense.replay.opcua_adapter import (
    OPCUAAdapterConfig,
    OPCUAContractError,
    ReadOnlyOPCUAAdapter,
)
from machinasense.schemas_v2 import TelemetryEnvelopeV2
from machinasense.storage.repository import PlatformRepository


def _gen_ephemeral_cert(dir_path: Path, name: str, app_uri: str) -> tuple[Path, Path]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.datetime.now(datetime.UTC)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [
                    x509.UniformResourceIdentifier(app_uri),
                    x509.DNSName("localhost"),
                    x509.DNSName(socket.gethostname()),
                ]
            ),
            critical=False,
        )
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=True,
                key_encipherment=True,
                data_encipherment=True,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .sign(key, hashes.SHA256())
    )
    cert_p = dir_path / f"{name}.der"
    key_p = dir_path / f"{name}.pem"
    cert_p.write_bytes(cert.public_bytes(serialization.Encoding.DER))
    key_p.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    return cert_p, key_p


def test_w16_opcua_x509_policy_validation_and_encrypted_loopback(tmp_path: Path) -> None:
    srv_cert, srv_key = _gen_ephemeral_cert(tmp_path, "srv", "urn:machinasense:test:server")
    cli_cert, cli_key = _gen_ephemeral_cert(tmp_path, "cli", "urn:machinasense:test:client")

    gw = IndustrialGateway(max_buffer_per_asset=16, max_clock_skew_s=100.0)
    # Fail closed: non-loopback without security_policy or certs MUST raise
    with pytest.raises(OPCUAContractError, match="security_policy"):
        OPCUAAdapterConfig(
            endpoint_url="opc.tcp://10.0.0.9:4840/",
            allowed_node_ids=("ns=2;i=2",),
            node_sensor_map={"ns=2;i=2": ("rig1", "PS1", "bar")},
            security_policy="None",
            local_loopback_test=False,
        ).validate()
    with pytest.raises(OPCUAContractError, match="cert"):
        OPCUAAdapterConfig(
            endpoint_url="opc.tcp://10.0.0.9:4840/",
            allowed_node_ids=("ns=2;i=2",),
            node_sensor_map={"ns=2;i=2": ("rig1", "PS1", "bar")},
            security_policy="Basic256Sha256_SignAndEncrypt",
            local_loopback_test=False,
        ).validate()

    # Live encrypted Basic256Sha256_SignAndEncrypt session on loopback
    from asyncua import Server, ua

    async def _run() -> None:
        server = Server()
        await server.init()
        await server.set_application_uri("urn:machinasense:test:server")
        await server.load_certificate(str(srv_cert))
        await server.load_private_key(str(srv_key))
        server.set_security_policy([ua.SecurityPolicyType.Basic256Sha256_SignAndEncrypt])
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        endpoint = f"opc.tcp://127.0.0.1:{port}/machinasense/secure/"
        server.set_endpoint(endpoint)
        idx = await server.register_namespace("urn:machinasense:test:ns")
        obj = await server.nodes.objects.add_object(idx, "Rig1")
        ps1 = await obj.add_variable(idx, "PS1", 159.8)
        ps1_nid = ps1.nodeid.to_string()

        async with server:
            cfg = OPCUAAdapterConfig(
                endpoint_url=endpoint,
                allowed_node_ids=(ps1_nid,),
                node_sensor_map={ps1_nid: ("rig1", "PS1", "bar")},
                security_policy="Basic256Sha256_SignAndEncrypt",
                application_uri="urn:machinasense:test:client",
                client_cert_path=str(cli_cert),
                client_key_path=str(cli_key),
                server_cert_path=str(srv_cert),
                local_loopback_test=False,
                publishing_interval_ms=100,
                max_reconnect_attempts=1,
            )
            adapter = ReadOnlyOPCUAAdapter(cfg, gw, tenant_id="sec_org")
            res = await adapter.read_once_and_subscribe(duration_s=0.3)
            assert res["connected"] is True and res["samples_ingested"] >= 1, res
            assert gw.health()["accepted_total"] >= 1

            # Untrusted/wrong pinned server cert MUST be rejected (fail closed)
            bad_cert, _ = _gen_ephemeral_cert(tmp_path, "evil_srv", "urn:evil:server")
            bad_cfg = OPCUAAdapterConfig(
                endpoint_url=endpoint,
                allowed_node_ids=(ps1_nid,),
                node_sensor_map={ps1_nid: ("rig1", "PS1", "bar")},
                security_policy="Basic256Sha256_SignAndEncrypt",
                application_uri="urn:machinasense:test:client",
                client_cert_path=str(cli_cert),
                client_key_path=str(cli_key),
                server_cert_path=str(bad_cert),
                local_loopback_test=False,
                max_reconnect_attempts=1,
            )
            bad_res = await ReadOnlyOPCUAAdapter(bad_cfg, gw, tenant_id="sec_org", source_name="opcua-bad").read_once_and_subscribe(duration_s=0.1)
            assert bad_res["connected"] is False, bad_res

    asyncio.run(_run())


def test_w17_gateway_event_reconciliation_zero_undocumented_loss(tmp_path: Path) -> None:
    gw = IndustrialGateway(max_buffer_per_asset=5, backpressure_policy="reject_newest", max_clock_skew_s=2.0)
    repo = PlatformRepository(tmp_path / "w17.db")
    repo.create_org("org1", "Org 1")
    repo.upsert_asset("org1", "rig1", "hydraulic_test_rig", "Rig 1")

    sent = 0
    results: dict[str, int] = {}
    for seq in (1, 1, 2, 3, 4, 5, 6, 7):  # includes 1 duplicate + 2 backpressure rejects
        sent += 1
        env = TelemetryEnvelopeV2(
            tenant_id="org1", asset_id="rig1", sensor_id="PS1", source_protocol="mqtt",
            acquisition_type="simulated_mqtt", sequence=seq,
            device_time_s=float(100 + (0 if seq != 4 else -10)),
            ingest_time_s=float(100.5 if seq != 3 else 115.0),
            unit="bar", value=150.0 + seq,
        )
        st = gw.ingest(env)
        results[st] = results.get(st, 0) + 1

    drained = gw.drain_asset("org1", "rig1", max_items=20)
    persisted = sum(1 for e in drained if repo.insert_telemetry_idempotent(e))
    h = gw.health()
    accounted = h["accepted_total"] + h["duplicates_total"] + h["rejected_total"] + h["dropped_backpressure_total"]
    assert accounted == sent, f"Lost events! sent={sent} accounted={accounted}"
    assert persisted == 5 and h["clock_skew_events_total"] == 2 and h["out_of_order_events_total"] == 1

    out_p = tmp_path / "gateway_reconciliation.json"
    out_p.write_text(json.dumps({"sent": sent, "accounted": accounted, "persisted_sqlite": persisted, "gateway_health": h, "statuses": results, "zero_undocumented_loss": True}, indent=2) + "\n", encoding="utf-8")
    assert json.loads(out_p.read_text(encoding="utf-8"))["zero_undocumented_loss"] is True
    repo.close()
