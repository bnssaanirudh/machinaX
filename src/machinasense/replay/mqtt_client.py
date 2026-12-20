"""Real paho-mqtt read-only subscriber wrapper feeding IndustrialGateway (C103).

Strictly read-only: exposes NO publish/command API.
Requires ``pip install -e ".[industrial]"`` (``paho-mqtt>=2.1``).
"""

from __future__ import annotations

import logging
import os
import ssl
import time
from typing import Any

from machinasense.replay.industrial_gateway import IndustrialGateway
from machinasense.replay.mqtt_adapter import (
    MQTTAdapterConfig,
    MQTTContractError,
    ReadOnlyMQTTAdapter,
)
from machinasense.schemas_v2 import normalize_to_envelope_v2

logger = logging.getLogger("machinasense.mqtt")


class ReadOnlyMQTTSubscriber:
    """Authenticated, reconnect-capable, read-only MQTT subscriber."""

    def __init__(
        self,
        config: MQTTAdapterConfig,
        gateway: IndustrialGateway,
        *,
        tenant_id: str = "default",
        expected_units: dict[str, str] | None = None,
        client_id: str = "machinasense-ro-sub",
        topics: tuple[str, ...] = ("machinasense/readonly/#",),
        reconnect_min_s: float = 1.0,
        reconnect_max_s: float = 30.0,
        ca_certs_path: str | None = None,
    ) -> None:
        config.validate()
        for t in topics:
            base = t.rstrip("#+")
            if not any(base.startswith(pref) or pref.startswith(base) for pref in config.allowed_topic_prefixes):
                raise MQTTContractError(f"Subscription topic '{t}' outside allowed_topic_prefixes")
        self.config = config
        self.adapter = ReadOnlyMQTTAdapter(config=config, expected_units=dict(expected_units or {}))
        self.gateway = gateway
        self.tenant_id = tenant_id
        self.client_id = client_id
        self.topics = topics
        self.reconnect_min_s = reconnect_min_s
        self.reconnect_max_s = reconnect_max_s
        self.ca_certs_path = ca_certs_path
        self.connected = False
        self.connect_count = 0
        self.disconnect_count = 0
        self.malformed_count = 0
        self.last_error = ""
        self._client: Any = None

    def publish(self, *_args: Any, **_kwargs: Any) -> None:
        raise PermissionError("ReadOnlyMQTTSubscriber forbids publish/command/actuation calls")

    def _on_connect(self, client: Any, _userdata: Any, _flags: Any, reason_code: Any, _props: Any = None) -> None:
        rc = getattr(reason_code, "value", reason_code)
        if rc == 0:
            self.connected = True
            self.connect_count += 1
            for t in self.topics:
                client.subscribe(t, qos=1)
            self.gateway.register_connection(self.client_id, protocol="mqtt", connected=True, detail="subscribed")
        else:
            self.connected = False
            self.last_error = f"CONNACK_ERROR:{rc}"
            self.gateway.register_connection(self.client_id, protocol="mqtt", connected=False, detail=self.last_error)

    def _on_disconnect(self, _client: Any, _userdata: Any, _flags: Any, reason_code: Any, _props: Any = None) -> None:
        self.connected = False
        self.disconnect_count += 1
        self.gateway.register_connection(
            self.client_id, protocol="mqtt", connected=False, detail=f"disconnected:{reason_code}"
        )

    def _on_message(self, _client: Any, _userdata: Any, msg: Any) -> None:
        import json

        now_s = time.time()
        try:
            self.adapter.handle_message(msg.topic, bytes(msg.payload), ingest_time_s=now_s)
            data = json.loads(bytes(msg.payload).decode("utf-8"))
            env = normalize_to_envelope_v2(
                data,
                source_protocol="mqtt",
                default_tenant=self.tenant_id,
                default_acquisition="simulated_mqtt",
                ingest_time_s=now_s,
            )
            self.gateway.ingest(env)
        except Exception as exc:
            self.malformed_count += 1
            self.last_error = f"{type(exc).__name__}: {exc}"
            logger.warning("Rejected MQTT message on %s: %s", getattr(msg, "topic", "?"), self.last_error)

    def start(self, *, timeout_s: float = 5.0) -> None:
        import paho.mqtt.client as mqtt

        client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=self.client_id,
            protocol=mqtt.MQTTv311,
        )
        client.reconnect_delay_set(min_delay=int(max(1, self.reconnect_min_s)), max_delay=int(max(1, self.reconnect_max_s)))
        if self.config.username:
            pwd = os.environ.get(self.config.password_env_var or "", "") if self.config.password_env_var else ""
            client.username_pw_set(self.config.username, pwd)
        if self.config.use_tls:
            client.tls_set(ca_certs=self.ca_certs_path, cert_reqs=ssl.CERT_REQUIRED)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        self._client = client
        client.connect(self.config.broker_host, self.config.broker_port, keepalive=30)
        client.loop_start()
        deadline = time.monotonic() + timeout_s
        while not self.connected and time.monotonic() < deadline:
            time.sleep(0.05)

    def stop(self) -> None:
        if self._client is not None:
            try:
                self._client.loop_stop()
                self._client.disconnect()
            finally:
                self._client = None
                self.connected = False
