"""MQTT-over-WebSocket link to a Philips Air+ device through the Versuni cloud.

The Air+ app talks to the device through AWS IoT. It publishes NCP commands to
``da_ctrl/<device>/to_ncp`` and receives port data on
``da_ctrl/<device>/from_ncp``. The connection is authorized by a custom AWS IoT
authorizer that checks the OAuth access token and a signature from the REST API.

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

import paho.mqtt.client as mqtt

from .const import (
    MQTT_AUTHORIZER,
    MQTT_HOST,
    MQTT_KEEPALIVE,
    MQTT_PATH,
    MQTT_PORT,
    PORT_CONTROL,
    TOPIC_FROM_DEVICE,
    TOPIC_TO_DEVICE,
)

_LOGGER = logging.getLogger(__name__)


def build_command(command: str, port: str, properties: dict[str, Any]) -> str:
    """Build an NCP command as sent by the Air+ app."""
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
    """Return (port name, properties) pairs found in a device message."""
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


class PhilipsMqttLink:
    """One MQTT connection for one device."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        device_mqtt_id: str,
        client_id: str,
        on_message: Callable[[dict[str, Any]], None],
        on_connection: Callable[[bool], None],
    ) -> None:
        """Initialize. Callbacks are invoked in the event loop."""
        self._loop = loop
        self._device = device_mqtt_id
        self._client_id = client_id
        self._on_message_cb = on_message
        self._on_connection_cb = on_connection
        self._topic_out = TOPIC_TO_DEVICE.format(device_id=device_mqtt_id)
        self._topic_in = TOPIC_FROM_DEVICE.format(device_id=device_mqtt_id)
        self._client: mqtt.Client | None = None
        self._lock = threading.Lock()
        self._connected = threading.Event()
        self._closing = False

    @property
    def connected(self) -> bool:
        """Return True if connected to the broker."""
        return self._connected.is_set()

    # -- paho callbacks (network thread) ------------------------------------

    def _on_connect(self, client: mqtt.Client, userdata: Any, flags: Any, reason: Any, props: Any = None) -> None:
        if client is not self._client:
            return
        if getattr(reason, "is_failure", False) or (isinstance(reason, int) and reason != 0):
            _LOGGER.warning("MQTT connection refused: %s", reason)
            return
        _LOGGER.debug("MQTT connected, subscribing to %s", self._topic_in)
        client.subscribe(self._topic_in, qos=0)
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
            _LOGGER.debug("Ignoring undecodable MQTT payload: %s", err)
            return
        for message in messages:
            _LOGGER.debug("MQTT message: %s", message)
            self._loop.call_soon_threadsafe(self._on_message_cb, message)

    # -- blocking operations (run in executor) ------------------------------

    def connect(self, access_token: str, signature: str, timeout: float = 20.0) -> bool:
        """Connect (blocking). Returns True once subscribed."""
        with self._lock:
            self._teardown()
            self._closing = False
            client = mqtt.Client(
                callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                client_id=self._client_id,
                transport="websockets",
                protocol=mqtt.MQTTv311,
            )
            client.ws_set_options(
                path=MQTT_PATH,
                headers={
                    "x-amz-customauthorizer-name": MQTT_AUTHORIZER,
                    "x-amz-customauthorizer-signature": signature,
                    "tenant": "da",
                    "content-type": "application/json",
                    "token-header": f"Bearer {access_token.strip()}",
                    "Sec-WebSocket-Protocol": "mqtt",
                },
            )
            client.tls_set(cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLS_CLIENT)
            # Reconnecting needs fresh credentials, which the coordinator
            # handles; keep paho's own retries slow so they do not interfere.
            client.reconnect_delay_set(min_delay=600, max_delay=600)
            client.on_connect = self._on_connect
            client.on_disconnect = self._on_disconnect
            client.on_message = self._on_message
            self._client = client
            try:
                client.connect(MQTT_HOST, MQTT_PORT, keepalive=MQTT_KEEPALIVE)
            except (OSError, ssl.SSLError, ValueError) as err:
                _LOGGER.warning("MQTT connect to %s failed: %s", MQTT_HOST, err)
                self._client = None
                return False
            client.loop_start()

        if self._connected.wait(timeout):
            return True
        _LOGGER.warning("MQTT connection not established within %ss", timeout)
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

    # -- publishing (thread-safe, non-blocking) -----------------------------

    def publish_command(self, command: str, port: str, properties: dict[str, Any]) -> bool:
        """Publish an NCP command."""
        client = self._client
        if client is None or not self._connected.is_set():
            return False
        payload = build_command(command, port, properties)
        _LOGGER.debug("MQTT publish %s: %s", self._topic_out, payload)
        result = client.publish(self._topic_out, payload, qos=1)
        return result.rc == mqtt.MQTT_ERR_SUCCESS

    def request_port(self, port: str) -> bool:
        """Ask the device to report a port's properties."""
        return self.publish_command("getPort", port, {})

    def set_properties(self, properties: dict[str, Any]) -> bool:
        """Write properties to the device's Control port."""
        return self.publish_command("setPort", PORT_CONTROL, properties)
