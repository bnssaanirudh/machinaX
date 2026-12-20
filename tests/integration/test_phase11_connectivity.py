"""Phase XI integration tests: live TCP MQTT (paho-mqtt), live TCP OPC-UA (asyncua), v2 envelope & gateway (C103-C106)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
import struct
import threading
import time
from pathlib import Path

import jsonschema
import pytest

from machinasense.replay.industrial_gateway import IndustrialGateway
from machinasense.replay.mqtt_adapter import MQTTAdapterConfig
from machinasense.replay.mqtt_client import ReadOnlyMQTTSubscriber
from machinasense.replay.opcua_adapter import (
    OPCUAAdapterConfig,
    OPCUAContractError,
    ReadOnlyOPCUAAdapter,
)
from machinasense.schemas_v2 import normalize_to_envelope_v2


def _enc_str(s: str) -> bytes:
    b = s.encode("utf-8")
    return struct.pack("!H", len(b)) + b


def _enc_rem_len(n: int) -> bytes:
    out = bytearray()
    while True:
        byte = n % 128
        n //= 128
        if n > 0:
            byte |= 0x80
        out.append(byte)
        if n == 0:
            break
    return bytes(out)


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return b""
        buf.extend(chunk)
    return bytes(buf)


def _recv_rem_len(sock: socket.socket) -> int | None:
    mult = 1
    val = 0
    while True:
        b = _recv_exact(sock, 1)
        if not b:
            return None
        val += (b[0] & 0x7F) * mult
        if (b[0] & 0x80) == 0:
            return val
        mult *= 128


def _mqtt_publish_pkt(topic: str, payload: bytes, *, qos: int = 1, pkt_id: int = 1) -> bytes:
    var = _enc_str(topic) + (struct.pack("!H", pkt_id) if qos else b"")
    body = var + payload
    hdr = bytes([0x30 | (qos << 1)]) + _enc_rem_len(len(body))
    return hdr + body


class _MiniMQTTBroker:
    """Minimal deterministic loopback TCP MQTT 3.1.1 broker for real socket integration testing."""

    def __init__(self, *, expected_user: str, expected_pass: str) -> None:
        self.expected_user = expected_user
        self.expected_pass = expected_pass
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.sock.settimeout(0.5)
        self.port = int(self.sock.getsockname()[1])
        self.stop_evt = threading.Event()
        self.clients: list[socket.socket] = []
        self.auth_failures = 0
        self.subscribed_evt = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self.stop_evt.set()
        for c in list(self.clients):
            with contextlib.suppress(OSError):
                c.close()
        with contextlib.suppress(OSError):
            self.sock.close()
        self._thread.join(timeout=2.0)

    def drop_clients(self) -> None:
        for c in list(self.clients):
            with contextlib.suppress(OSError):
                c.close()
        self.clients.clear()
        self.subscribed_evt.clear()

    def send_publish(self, topic: str, payload: bytes, *, qos: int = 1, pkt_id: int = 1) -> None:
        pkt = _mqtt_publish_pkt(topic, payload, qos=qos, pkt_id=pkt_id)
        for c in list(self.clients):
            with contextlib.suppress(OSError):
                c.sendall(pkt)

    def _serve(self) -> None:
        while not self.stop_evt.is_set():
            try:
                conn, _ = self.sock.accept()
            except (TimeoutError, OSError):
                continue
            threading.Thread(target=self._handle_client, args=(conn,), daemon=True).start()

    def _handle_client(self, conn: socket.socket) -> None:
        conn.settimeout(0.5)
        try:
            while not self.stop_evt.is_set():
                try:
                    hdr = _recv_exact(conn, 1)
                except TimeoutError:
                    continue
                if not hdr:
                    break
                pkt_type = hdr[0] >> 4
                rem = _recv_rem_len(conn)
                if rem is None:
                    break
                body = _recv_exact(conn, rem)
                if len(body) < rem:
                    break
                if pkt_type == 1:  # CONNECT
                    # Skip proto name/level, read flags
                    plen = struct.unpack("!H", body[:2])[0]
                    pos = 2 + plen + 1
                    flags = body[pos]
                    pos += 3  # flags + keepalive
                    clen = struct.unpack("!H", body[pos : pos + 2])[0]
                    pos += 2 + clen
                    user = pwd = ""
                    if flags & 0x80:
                        ulen = struct.unpack("!H", body[pos : pos + 2])[0]
                        pos += 2
                        user = body[pos : pos + ulen].decode("utf-8")
                        pos += ulen
                    if flags & 0x40:
                        pwlen = struct.unpack("!H", body[pos : pos + 2])[0]
                        pos += 2
                        pwd = body[pos : pos + pwlen].decode("utf-8")
                    if user != self.expected_user or pwd != self.expected_pass:
                        self.auth_failures += 1
                        conn.sendall(b"\x20\x02\x00\x04")  # bad username/password
                        break
                    self.clients.append(conn)
                    conn.sendall(b"\x20\x02\x00\x00")
                elif pkt_type == 8:  # SUBSCRIBE
                    pid = body[:2]
                    conn.sendall(b"\x90\x03" + pid + b"\x01")
                    self.subscribed_evt.set()
                elif pkt_type == 12:  # PINGREQ
                    conn.sendall(b"\xD0\x00")
                elif pkt_type == 14:  # DISCONNECT
                    break
        except OSError:
            pass
        finally:
            if conn in self.clients:
                self.clients.remove(conn)
            with contextlib.suppress(OSError):
                conn.close()


def test_live_tcp_mqtt_auth_reconnect_dup_malformed_outage(monkeypatch: pytest.MonkeyPatch) -> None:
    broker = _MiniMQTTBroker(expected_user="machina_reader", expected_pass="test-local-pw-123")
    broker.start()
    try:
        monkeypatch.setenv("MSX_MQTT_TEST_PW", "test-local-pw-123")
        gw = IndustrialGateway(max_buffer_per_asset=16, max_clock_skew_s=100.0)
        cfg = MQTTAdapterConfig(
            broker_host="127.0.0.1",
            broker_port=broker.port,
            use_tls=False,
            username="machina_reader",
            password_env_var="MSX_MQTT_TEST_PW",
            local_loopback_test=True,
        )
        sub = ReadOnlyMQTTSubscriber(cfg, gw, tenant_id="t_demo", expected_units={"PS1": "bar"}, reconnect_min_s=1.0, reconnect_max_s=1.0)
        with pytest.raises(PermissionError):
            sub.publish("machinasense/readonly/a", b"{}")
        sub.start(timeout_s=5.0)
        assert sub.connected is True
        assert broker.subscribed_evt.wait(timeout=3.0)

        now = time.time()
        good = json.dumps({"asset_id": "rig1", "channel": "PS1", "sequence": 1, "device_time_s": now, "unit": "bar", "value": 155.4}).encode()
        broker.send_publish("machinasense/readonly/rig1", good, qos=1, pkt_id=1)
        broker.send_publish("machinasense/readonly/rig1", good, qos=1, pkt_id=2)  # duplicate
        broker.send_publish("machinasense/readonly/rig1", b'{"bad":NaN}', qos=1, pkt_id=3)  # malformed
        broker.send_publish("factory/cmd/stop", good, qos=1, pkt_id=4)  # unexpected topic
        time.sleep(0.4)

        h = gw.health()
        assert h["accepted_total"] == 1
        assert h["duplicates_total"] == 1
        assert sub.malformed_count >= 2

        # Force broker outage -> verify reconnect!
        broker.drop_clients()
        deadline = time.monotonic() + 5.0
        while sub.connect_count < 2 and time.monotonic() < deadline:
            time.sleep(0.1)
        assert sub.disconnect_count >= 1
        assert sub.connect_count >= 2
        assert broker.subscribed_evt.wait(timeout=3.0)
        sub.stop()

        # Verify wrong password fails cleanly
        monkeypatch.setenv("MSX_MQTT_TEST_PW", "wrong-pw")
        bad_sub = ReadOnlyMQTTSubscriber(cfg, gw, client_id="bad-auth-sub")
        bad_sub.start(timeout_s=1.0)
        assert bad_sub.connected is False
        assert broker.auth_failures >= 1
        bad_sub.stop()
    finally:
        broker.stop()


def test_live_tcp_opcua_readonly_and_node_allowlist() -> None:
    from asyncua import Server

    async def _run() -> None:
        server = Server()
        await server.init()
        # Bind free loopback port
        tmp_s = socket.socket()
        tmp_s.bind(("127.0.0.1", 0))
        port = tmp_s.getsockname()[1]
        tmp_s.close()
        endpoint = f"opc.tcp://127.0.0.1:{port}/machinasense/server/"
        server.set_endpoint(endpoint)
        idx = await server.register_namespace("http://machinasense.local/test")
        obj = await server.nodes.objects.add_object(idx, "Rig1")
        ps1 = await obj.add_variable(idx, "PS1", 162.5)
        cmd = await obj.add_variable(idx, "ValveCmd", 0.0)
        ps1_nid = ps1.nodeid.to_string()
        cmd_nid = cmd.nodeid.to_string()

        async with server:
            gw = IndustrialGateway(max_buffer_per_asset=32, max_clock_skew_s=100.0)
            cfg = OPCUAAdapterConfig(
                endpoint_url=endpoint,
                allowed_node_ids=(ps1_nid,),
                node_sensor_map={ps1_nid: ("rig1", "PS1", "bar")},
                local_loopback_test=True,
                publishing_interval_ms=100,
            )
            adapter = ReadOnlyOPCUAAdapter(cfg, gw, tenant_id="t_opc")
            with pytest.raises(PermissionError):
                adapter.write_value(ps1_nid, 0.0)
            with pytest.raises(PermissionError):
                adapter.call_method("stop")
            with pytest.raises(OPCUAContractError, match="not in allowed_node_ids"):
                adapter.ingest_node_sample(cmd_nid, 1.0)

            res = await adapter.read_once_and_subscribe(duration_s=0.4)
            assert res["connected"] is True and res["samples_ingested"] >= 1
            assert gw.health()["accepted_total"] >= 1

        # Dead endpoint triggers reconnect attempts cleanly
        dead = ReadOnlyOPCUAAdapter(
            OPCUAAdapterConfig(
                endpoint_url=f"opc.tcp://127.0.0.1:{port}/dead/",
                allowed_node_ids=(ps1_nid,),
                node_sensor_map={ps1_nid: ("rig1", "PS1", "bar")},
                local_loopback_test=True,
                max_reconnect_attempts=2,
            ),
            gw,
        )
        dres = await dead.read_once_and_subscribe(duration_s=0.1)
        assert dres["connected"] is False and dres["reconnects"] == 2

    asyncio.run(_run())


def test_unified_envelope_v2_schema_and_gateway_isolation() -> None:
    schema = json.loads(Path("schemas/telemetry_envelope.v2.schema.json").read_text(encoding="utf-8"))
    rows = [
        ("mqtt", {"asset_id": "a1", "channel": "PS1", "sequence": 1, "device_time_s": 10.0, "unit": "bar", "value": 150.0}),
        ("opcua", {"device_id": "a1", "node_id": "TS1", "seq": 2, "ts": 10.0, "unit": "C", "value": 42.3}),
        ("csv", {"machine_id": "a1", "sensor_id": "FS1", "sequence": 3, "timestamp_s": 10.0, "unit": "l/min", "value": "", "flags": "MISSING_IN_CSV"}),
        ("replay", {"asset_id": "a1", "channel": "VS1", "sequence": 4, "device_time_s": 10.0, "unit": "mm/s", "value": 0.9, "synthetic_or_recorded": "recorded"}),
    ]
    gw = IndustrialGateway(max_buffer_per_asset=2, backpressure_policy="reject_newest", max_clock_skew_s=2.0)
    for proto, raw in rows:
        env = normalize_to_envelope_v2(raw, source_protocol=proto, default_tenant="acme", ingest_time_s=10.5)  # type: ignore[arg-type]
        jsonschema.validate(instance=env.model_dump(mode="json"), schema=schema)
        gw.ingest(env)

    h = gw.health()
    assert h["accepted_total"] == 2 and h["rejected_total"] == 2

    # Clock skew & out-of-order flags
    gw2 = IndustrialGateway(max_buffer_per_asset=10, max_clock_skew_s=2.0)
    e1 = normalize_to_envelope_v2({"asset_id": "b1", "channel": "PS1", "sequence": 1, "device_time_s": 100.0, "unit": "bar", "value": 1.0}, source_protocol="json", ingest_time_s=100.2)
    e2 = normalize_to_envelope_v2({"asset_id": "b1", "channel": "PS1", "sequence": 2, "device_time_s": 90.0, "unit": "bar", "value": 2.0}, source_protocol="json", ingest_time_s=110.0)
    gw2.ingest(e1)
    gw2.ingest(e2)
    drained = gw2.drain_asset("default", "b1")
    assert "CLOCK_SKEW" in drained[1].quality_flags
    assert "OUT_OF_ORDER" in drained[1].quality_flags

    # Strict cross-asset/tenant queue rejection
    q = gw2._queues[("default", "b1")]
    other = normalize_to_envelope_v2({"asset_id": "b2", "channel": "PS1", "sequence": 1, "device_time_s": 1.0, "unit": "bar", "value": 1.0}, source_protocol="json", default_tenant="other")
    with pytest.raises(ValueError, match="isolation violation"):
        q.ingest(other)
