# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""!
@file mqtt_agent.py
@brief Anonymous MQTT client for the Scenescape handheld.

Connects to the Scenescape broker with TLS but without credentials
(``allow_anonymous true`` is set in the EN Mosquitto config).  The
same Django username / password used for REST auth would work here too
once the broker ACL plugin is wired up, but for the current demo the
anonymous connection is sufficient.

The app uses WebSockets over TLS on port 443 at /mqtt on the REST host,
without certificate verification. Explicit TCP connections remain supported.

Topics published:
  scenescape/sys/child/status/<scene_uid>   — heartbeat JSON every 30 s

Topics that callers may subscribe to after connect():
  scenescape/data/scene/<scene_uid>/+       — future: detections from parent
"""

import json
import logging
import os
import ssl
import threading
import time
from urllib.parse import urlparse

log = logging.getLogger(__name__)

_mqtt_mod = None


def _mqtt():
    """!Lazy-import paho so config helpers import without the MQTT stack."""
    global _mqtt_mod
    if _mqtt_mod is None:
        import paho.mqtt.client as mqtt_client

        _mqtt_mod = mqtt_client
    return _mqtt_mod


# Tests and call sites that historically used ``mqtt_agent.mqtt`` keep working.
class _MqttProxy:
    def __getattr__(self, name):
        return getattr(_mqtt(), name)


mqtt = _MqttProxy()

# Default CA cert path (optional; loopback EN uses verify=False instead).
_DEFAULT_CA = os.path.expanduser("~/scenescape/manager/secrets/certs/scenescape-ca.pem")

TOPIC_BASE = "scenescape"


def _broker_from_rest_url(rest_url: str, port: int = 1883) -> tuple[str, int]:
    """!Derive (host, port) from a REST base URL.

    @param rest_url  e.g. ``https://localhost`` or ``https://192.168.1.10``.
    @param port      MQTT port (default 1883).
    @return          (hostname, port) tuple.
    """
    parsed = urlparse(rest_url)
    host = parsed.hostname or rest_url
    return host, port


class MqttAgent:
    """!Anonymous MQTT client that maintains a persistent broker connection.

    @param broker_host  MQTT broker hostname / IP.
    @param broker_port  MQTT broker port (default 1883).
    @param ca_cert      Path to the CA cert PEM for TLS verification, ``False`` for
                        TLS without verification (EN loopback default), or ``None``
                        for plain MQTT.
    """

    # Heartbeat interval in seconds.
    _HEARTBEAT_S = 30

    def __init__(
        self,
        broker_host: str,
        broker_port: int = 1883,
        ca_cert: str | bool | None = False,
        *,
        transport: str = "tcp",
        websocket_path: str = "/mqtt",
    ):
        self._host = broker_host
        self._port = broker_port
        self._ca_cert = ca_cert
        self._scene_uid: str | None = None
        self._connected = False
        self._lock = threading.Lock()
        self._hb_thread: threading.Thread | None = None
        self._stop_event = threading.Event()

        mqtt_mod = _mqtt()
        self._client = mqtt_mod.Client(mqtt_mod.CallbackAPIVersion.VERSION2, transport=transport)
        if transport == "websockets":
            self._client.ws_set_options(path=websocket_path)
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_log = self._on_log
        self._subscriptions: dict[str, tuple] = {}

    # ── Connection ────────────────────────────────────────────────────────────

    def connect(self) -> None:
        """!Connect to the broker and start the network loop.

        Uses TLS when the EN broker expects it.  ``ca_cert=False`` enables TLS
        without certificate verification (typical loopback EN PoC).

        @raises RuntimeError if the connection attempt fails.
        """
        if self._ca_cert is False:
            self._client.tls_set(cert_reqs=ssl.CERT_NONE)
            self._client.tls_insecure_set(True)
            log.info("MQTT TLS enabled (verify disabled)")
        elif self._ca_cert and os.path.exists(self._ca_cert):
            self._client.tls_set(
                ca_certs=self._ca_cert,
                tls_version=ssl.PROTOCOL_TLS_CLIENT,
            )
            if self._host in ("localhost", "127.0.0.1"):
                self._client.tls_insecure_set(True)
            log.info("MQTT TLS enabled — CA: %s", self._ca_cert)
        else:
            log.warning(
                "MQTT connecting without TLS (ca_cert=%s)",
                self._ca_cert,
            )

        log.info("Connecting to MQTT broker %s:%d (anonymous)", self._host, self._port)
        rc = self._client.connect(self._host, self._port, keepalive=60)
        if rc != _mqtt().MQTT_ERR_SUCCESS:
            raise RuntimeError(f"MQTT connect failed (rc={rc})")
        self._client.loop_start()
        if not self.wait_connected(timeout=5.0):
            raise RuntimeError("MQTT connect timed out waiting for broker ACK")

    def disconnect(self) -> None:
        """!Gracefully disconnect and stop the heartbeat thread."""
        self._stop_event.set()
        self._client.loop_stop()
        self._client.disconnect()
        log.debug("MQTT disconnected")

    @property
    def connected(self) -> bool:
        """!True when the broker connection is established."""
        with self._lock:
            return self._connected

    def wait_connected(self, timeout: float = 5.0) -> bool:
        """!Block until connected or *timeout* seconds elapse."""
        deadline = time.monotonic() + max(0.0, timeout)
        while time.monotonic() < deadline:
            if self.connected:
                return True
            time.sleep(0.02)
        return self.connected

    # ── Scene binding ─────────────────────────────────────────────────────────

    def bind_scene(self, scene_uid: str) -> None:
        """!Set the child scene UID for heartbeat publishing.

        @param scene_uid  UUID of this handheld's child scene.
        """
        self._scene_uid = scene_uid
        log.debug("MQTT bound to scene %s", scene_uid)
        if self._connected:
            self._send_heartbeat()

    # ── Publishing ────────────────────────────────────────────────────────────

    def add_subscription(self, topic: str, callback, qos: int = 1) -> None:
        """!Subscribe and keep the callback across broker reconnects."""
        self._subscriptions[topic] = (callback, qos)
        if not self.connected:
            return
        self._client.subscribe(topic, qos=qos)
        self._client.message_callback_add(topic, callback)

    def remove_subscription(self, topic: str) -> None:
        """!Drop a subscription added with :meth:`add_subscription`."""
        self._subscriptions.pop(topic, None)
        try:
            self._client.unsubscribe(topic)
            self._client.message_callback_remove(topic)
        except Exception:
            log.debug("MQTT unsubscribe skipped for %s", topic, exc_info=True)

    def _restore_subscriptions(self) -> None:
        for topic, (callback, qos) in list(self._subscriptions.items()):
            self._client.subscribe(topic, qos=qos)
            self._client.message_callback_add(topic, callback)

    def publish(self, topic: str, payload: str | bytes, qos: int = 0) -> None:
        """!Publish a message if connected; silently drops when disconnected.

        @param topic    Full MQTT topic string.
        @param payload  Message payload (str or bytes).
        @param qos      QoS level (0, 1, or 2).
        """
        if not self.connected:
            log.debug("MQTT not connected — drop publish to %s", topic)
            return
        self._client.publish(topic, payload, qos=qos)

    def publish_sensor(self, scene_uid: str, payload: dict) -> None:
        """!Publish a sensor detection payload to the standard Scenescape topic.

        Topic: ``scenescape/data/sensor/<scene_uid>``

        @param scene_uid  UUID of the scene (used as sensor_id here).
        @param payload    Detection dict; will be JSON-serialised.
        """
        topic = f"{TOPIC_BASE}/data/sensor/{scene_uid}"
        self.publish(topic, json.dumps(payload))

    def publish_camera(self, payload: dict, qos: int = 0) -> None:
        """!Publish a detector payload to scenescape/data/camera/{camera_id}.

        @param payload  Detector message dict (must include ``id`` camera_id).
        @param qos      MQTT QoS (1 for one-shot empty-objects expire frames).
        """
        camera_id = payload.get("id")
        if not camera_id:
            log.warning("MQTT camera publish skipped — missing payload id")
            return
        topic = f"{TOPIC_BASE}/data/camera/{camera_id}"
        self.publish(topic, json.dumps(payload), qos=qos)
        log.debug(
            "MQTT publish → %s (%d object categories)", topic, len(payload.get("objects") or {})
        )

    # ── Internal callbacks ────────────────────────────────────────────────────

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            with self._lock:
                self._connected = True
            log.debug("MQTT connected to %s:%d", self._host, self._port)
            self._restore_subscriptions()
            self._start_heartbeat()
        else:
            log.error("MQTT connect refused (rc=%s)", reason_code)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        with self._lock:
            self._connected = False
        if reason_code != 0:
            log.warning("MQTT unexpected disconnect (rc=%s)", reason_code)

    def _on_log(self, client, userdata, level, buf):
        if level == _mqtt().MQTT_LOG_ERR:
            log.error("MQTT: %s", buf)

    # ── Heartbeat ─────────────────────────────────────────────────────────────

    def _start_heartbeat(self) -> None:
        if self._hb_thread and self._hb_thread.is_alive():
            return
        self._stop_event.clear()
        self._hb_thread = threading.Thread(
            target=self._heartbeat_loop, daemon=True, name="mqtt-heartbeat"
        )
        self._hb_thread.start()

    def _heartbeat_loop(self) -> None:
        while not self._stop_event.wait(self._HEARTBEAT_S):
            self._send_heartbeat()

    def _send_heartbeat(self) -> None:
        if not self._scene_uid:
            return
        topic = f"{TOPIC_BASE}/sys/child/status/{self._scene_uid}"
        payload = json.dumps({"status": "online", "type": "handheld"})
        self.publish(topic, payload, qos=1)
        log.debug("MQTT heartbeat → %s", topic)
