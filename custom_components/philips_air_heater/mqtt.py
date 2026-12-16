"""MQTT-over-WebSocket links to Philips Air+ devices.

Philips runs two Air+ clouds, and a device lives on one of them:

* **Versuni** (newer devices, e.g. AC0650/AC1715): NCP commands are published
  to ``da_ctrl/<device>/to_ncp`` and port data arrives on
  ``da_ctrl/<device>/from_ncp``. The connection is authorized by a custom AWS
  IoT authorizer that checks the OAuth access token and a signature.
* **MxChip** ("v3" devices, e.g. AC3737 and the CX5120 heater): standard AWS IoT
  device shadows. Writes go to ``state.desired`` and the device answers in
  ``state.reported``. The connection uses a pre-signed WebSocket URL that is
  valid for about an hour.

Both links hand the integration a flat ``{property id: value}`` dict.

paho-mqtt runs its network loop in its own thread. Every callback into the
integration therefore goes through ``loop.call_soon_threadsafe``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextlib
from datetime import UTC, datetime
import json
import logging
import secrets
import ssl
import threading
from typing import Any
from urllib.parse import urlparse
import uuid

import paho.mqtt.client as mqtt

from .const import (
    MQTT_AUTHORIZER,
    MQTT_HOST,
    MQTT_KEEPALIVE,
    MQTT_PATH,
    MQTT_PORT,
    PORT_CONFIG,
    PORT_CONTROL,
    PORT_STATUS,
    TOPIC_FROM_DEVICE,
    TOPIC_TO_DEVICE,
)

_LOGGER = logging.getLogger(__name__)

PropertiesCallback = Callable[[dict[str, Any]], None]
ConnectionCallback = Callable[[bool], None]


# ---------------------------------------------------------------------------
# Message helpers
# ---------------------------------------------------------------------------


def build_command(command: str, port: str, properties: dict[str, Any]) -> str:
    """Build an NCP command as sent by the Air+ app (Versuni cloud)."""
    return json.dumps(
        {
            "cid": secrets.token_hex(4),
            "time": datetime.now(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "type": "command",
            "cn": command,
            "ct": "mobile",
            "data": {"portName": port, "properties": properties},
        },
        separators=(",", ":"),
    )


def split_payload(payload: str) -> list[dict[str, Any]]:
    """Decode a payload that may hold several concatenated JSON objects."""
    decoder = json.JSONDecoder()
    out: list[dict[str, Any]] = []
    idx = 0
    length = len(payload)
    while idx < length:
        while idx < length and payload[idx].isspace():
            idx += 1
        if idx >= length:
            break
        obj, idx = decoder.raw_decode(payload, idx)
        if isinstance(obj, dict):
            out.append(obj)
    return out


def extract_port_data(message: dict[str, Any]) -> list[tuple[str | None, dict[str, Any]]]:
    """Return (port name, properties) pairs found in a Versuni device message."""
    data = message.get("data")
    items: list[Any]
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        items = [data]
    else:
        return []
    result: list[tuple[str | None, dict[str, Any]]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        props = item.get("properties")
        if isinstance(props, dict) and props:
            result.append((item.get("portName"), props))
    return result


def ncp_properties(message: dict[str, Any]) -> dict[str, Any]:
    """Flatten a Versuni message into properties.

    Status/Config/Control data is merged as-is; other ports are prefixed with
    their name so they cannot overwrite status values.
    """
    out: dict[str, Any] = {}
    for port, props in extract_port_data(message):
        if port in (None, PORT_STATUS, PORT_CONFIG, PORT_CONTROL):
            out.update(props)
        else:
            out.update({f"{port}.{k}": v for k, v in props.items()})
    return out


def shadow_reported(topic: str, message: dict[str, Any]) -> dict[str, Any]:
    """Reported properties from an AWS IoT shadow message, if any."""
    if topic.endswith("/get/accepted") or topic.endswith("/update/accepted"):
        reported = (message.get("state") or {}).get("reported")
        return reported if isinstance(reported, dict) else {}
    if topic.endswith("/update/documents"):
        reported = ((message.get("current") or {}).get("state") or {}).get("reported")
        return reported if isinstance(reported, dict) else {}
    return {}


# ---------------------------------------------------------------------------
# Links
# ---------------------------------------------------------------------------


class _MqttLink:
    """paho plumbing shared by both clouds."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        on_properties: PropertiesCallback,
        on_connection: ConnectionCallback,
    ) -> None:
        self._loop = loop
        self._on_properties_cb = on_properties
        self._on_connection_cb = on_connection
        self._client: mqtt.Client | None = None
        self._lock = threading.Lock()
        self._connected = threading.Event()
        self._closing = False

    @property
    def connected(self) -> bool:
        """Return True if connected to the broker."""
        return self._connected.is_set()

    # subclasses implement these
    def _subscriptions(self) -> list[str]:
        raise NotImplementedError

    def _properties_from(self, topic: str, message: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    def request_status(self) -> bool:
        """Ask the device to report its state."""
        raise NotImplementedError

    def set_properties(self, properties: dict[str, Any]) -> bool:
        """Write properties to the device."""
        raise NotImplementedError

    # -- paho callbacks (network thread) ------------------------------------

    def _on_connect(self, client: mqtt.Client, userdata: Any, flags: Any, reason: Any, props: Any = None) -> None:
        if client is not self._client:
            return
        if getattr(reason, "is_failure", False) or (isinstance(reason, int) and reason != 0):
            _LOGGER.warning("MQTT connection refused: %s", reason)
            return
        for topic in self._subscriptions():
            _LOGGER.debug("MQTT subscribe %s", topic)
            client.subscribe(topic, qos=1)
        self._connected.set()
        self._loop.call_soon_threadsafe(self._on_connection_cb, True)

    def _on_disconnect(self, client: mqtt.Client, userdata: Any, *args: Any) -> None:
        if client is not self._client:
            return
        was_connected = self._connected.is_set()
        self._connected.clear()
        _LOGGER.debug("MQTT disconnected (%s)", args)
        if was_connected and not self._closing:
            self._loop.call_soon_threadsafe(self._on_connection_cb, False)

    def _on_message(self, client: mqtt.Client, userdata: Any, msg: mqtt.MQTTMessage) -> None:
        if client is not self._client:
            return
        try:
            messages = split_payload(msg.payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as err:
            _LOGGER.debug("Ignoring undecodable MQTT payload on %s: %s", msg.topic, err)
            return
        for message in messages:
            _LOGGER.debug("MQTT %s: %s", msg.topic, message)
            props = self._properties_from(msg.topic, message)
            if props:
                self._loop.call_soon_threadsafe(self._on_properties_cb, props)

    # -- blocking operations (run in executor) ------------------------------

    def _connect(
        self,
        host: str,
        path: str,
        client_id: str,
        headers: dict[str, str] | None,
        timeout: float,
    ) -> bool:
        with self._lock:
            self._teardown()
            self._closing = False
            client = mqtt.Client(
                callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                client_id=client_id,
                transport="websockets",
                protocol=mqtt.MQTTv311,
            )
            client.ws_set_options(path=path, headers=headers)
            client.tls_set(cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLS_CLIENT)
            # Reconnecting needs fresh credentials, which the coordinator
            # handles; keep paho's own retries slow so they do not interfere.
            client.reconnect_delay_set(min_delay=600, max_delay=600)
            client.on_connect = self._on_connect
            client.on_disconnect = self._on_disconnect
            client.on_message = self._on_message
            self._client = client
            try:
                client.connect(host, MQTT_PORT, keepalive=MQTT_KEEPALIVE)
            except (OSError, ssl.SSLError, ValueError) as err:
                _LOGGER.warning("MQTT connect to %s failed: %s", host, err)
                self._client = None
                return False
            client.loop_start()

        if self._connected.wait(timeout):
            return True
        _LOGGER.warning("MQTT connection to %s not established within %ss", host, timeout)
        with self._lock:
            self._teardown()
        return False

    def disconnect(self) -> None:
        """Disconnect (blocking)."""
        with self._lock:
            self._closing = True
            self._teardown()

    def _teardown(self) -> None:
        client, self._client = self._client, None
        self._connected.clear()
        if client is None:
            return
        with contextlib.suppress(Exception):
            client.disconnect()
        with contextlib.suppress(Exception):
            client.loop_stop()

    def _publish(self, topic: str, payload: str) -> bool:
        client = self._client
        if client is None or not self._connected.is_set():
            return False
        _LOGGER.debug("MQTT publish %s: %s", topic, payload)
        return client.publish(topic, payload, qos=1).rc == mqtt.MQTT_ERR_SUCCESS


class VersuniLink(_MqttLink):
    """Versuni cloud: NCP commands over custom-authorizer MQTT."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        device_mqtt_id: str,
        client_id: str,
        on_properties: PropertiesCallback,
        on_connection: ConnectionCallback,
    ) -> None:
        """Initialize."""
        super().__init__(loop, on_properties, on_connection)
        self._client_id = client_id
        self._topic_out = TOPIC_TO_DEVICE.format(device_id=device_mqtt_id)
        self._topic_in = TOPIC_FROM_DEVICE.format(device_id=device_mqtt_id)

    def connect(self, access_token: str, signature: str, timeout: float = 20.0) -> bool:
        """Connect (blocking)."""
        headers = {
            "x-amz-customauthorizer-name": MQTT_AUTHORIZER,
            "x-amz-customauthorizer-signature": signature,
            "tenant": "da",
            "content-type": "application/json",
            "token-header": f"Bearer {access_token.strip()}",
            "Sec-WebSocket-Protocol": "mqtt",
        }
        return self._connect(MQTT_HOST, MQTT_PATH, self._client_id, headers, timeout)

    def _subscriptions(self) -> list[str]:
        return [self._topic_in]

    def _properties_from(self, topic: str, message: dict[str, Any]) -> dict[str, Any]:
        return ncp_properties(message)

    def request_status(self) -> bool:
        """Ask for the Status and Config ports."""
        ok = self._publish(self._topic_out, build_command("getPort", PORT_STATUS, {}))
        self._publish(self._topic_out, build_command("getPort", PORT_CONFIG, {}))
        return ok

    def set_properties(self, properties: dict[str, Any]) -> bool:
        """Write properties to the Control port."""
        return self._publish(self._topic_out, build_command("setPort", PORT_CONTROL, properties))


class ShadowLink(_MqttLink):
    """MxChip cloud: AWS IoT device shadow over a pre-signed WebSocket URL."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        thing_name: str,
        on_properties: PropertiesCallback,
        on_connection: ConnectionCallback,
    ) -> None:
        """Initialize."""
        super().__init__(loop, on_properties, on_connection)
        self._base = f"$aws/things/{thing_name}/shadow"

    def connect(self, mqtt_info: dict[str, Any], timeout: float = 20.0) -> bool:
        """Connect (blocking) with the info returned by the mqttInfo API."""
        url = urlparse(str(mqtt_info.get("host") or ""))
        host = mqtt_info.get("endpoint") or url.hostname
        path = mqtt_info.get("path") or (url.path + (f"?{url.query}" if url.query else ""))
        client_id = mqtt_info.get("client_id") or f"ha-{uuid.uuid4().hex}"
        if not host or not path:
            _LOGGER.warning("Incomplete MQTT info: %s", list(mqtt_info))
            return False
        if not path.startswith("/"):
            path = f"/{path}"
        return self._connect(str(host), str(path), str(client_id), None, timeout)

    def _subscriptions(self) -> list[str]:
        return [
            f"{self._base}/get/accepted",
            f"{self._base}/get/rejected",
            f"{self._base}/update/accepted",
            f"{self._base}/update/rejected",
            f"{self._base}/update/documents",
        ]

    def _properties_from(self, topic: str, message: dict[str, Any]) -> dict[str, Any]:
        if topic.endswith("/rejected"):
            _LOGGER.warning("Shadow request rejected on %s: %s", topic, message)
            return {}
        return shadow_reported(topic, message)

    def request_status(self) -> bool:
        """Ask for the shadow document (the device also answers with a fresh report)."""
        return self._publish(f"{self._base}/get", "{}")

    def set_properties(self, properties: dict[str, Any]) -> bool:
        """Write desired properties to the shadow."""
        payload = json.dumps(
            {"state": {"desired": properties}, "clientToken": uuid.uuid4().hex},
            separators=(",", ":"),
        )
        return self._publish(f"{self._base}/update", payload)
