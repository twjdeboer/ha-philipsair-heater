"""Shared fixtures."""

from __future__ import annotations

from collections.abc import Generator
import time
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.philips_air_heater.const import (
    CONF_ACCESS_TOKEN,
    CONF_DEVICE_MODEL,
    CONF_DEVICE_NAME,
    CONF_DEVICE_UUID,
    CONF_REFRESH_TOKEN,
    CONF_TOKEN_EXPIRES_AT,
    CONF_USER_ID,
    DOMAIN,
)

DEVICE_UUID = "12345678-aaaa-bbbb-cccc-1234567890ab"
USER_ID = "87654321-dddd-eeee-ffff-ba0987654321"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: Any) -> None:
    """Enable custom integrations in every test."""


class FakeLink:
    """Stand-in for PhilipsMqttLink that records what is sent."""

    instances: list[FakeLink] = []

    def __init__(self, loop, device_mqtt_id, client_id, on_message, on_connection) -> None:
        self.device_mqtt_id = device_mqtt_id
        self.client_id = client_id
        self.on_message = on_message
        self.on_connection = on_connection
        self.connected = False
        self.sent: list[dict[str, Any]] = []
        self.requested: list[str] = []
        FakeLink.instances.append(self)

    def connect(self, access_token: str, signature: str, timeout: float = 20.0) -> bool:
        self.connected = True
        self.token = access_token
        self.signature = signature
        return True

    def disconnect(self) -> None:
        self.connected = False

    def request_port(self, port: str) -> bool:
        self.requested.append(port)
        return True

    def set_properties(self, properties: dict[str, Any]) -> bool:
        self.sent.append(properties)
        return True


@pytest.fixture
def fake_link() -> Generator[type[FakeLink]]:
    """Patch the MQTT link."""
    FakeLink.instances = []
    with patch("custom_components.philips_air_heater.coordinator.PhilipsMqttLink", FakeLink):
        yield FakeLink


@pytest.fixture
def mock_cloud_api() -> Generator[AsyncMock]:
    """Patch REST calls used by the coordinator."""
    with (
        patch(
            "custom_components.philips_air_heater.coordinator.PhilipsCloudApi.signature",
            AsyncMock(return_value="sig"),
        ) as sig,
        patch(
            "custom_components.philips_air_heater.coordinator.PhilipsCloudApi.user_id",
            AsyncMock(return_value=USER_ID),
        ),
    ):
        yield sig


@pytest.fixture
def config_entry() -> MockConfigEntry:
    """A configured heater."""
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=DEVICE_UUID,
        title="Living room heater",
        data={
            "email": "someone@example.com",
            CONF_ACCESS_TOKEN: "access",
            CONF_REFRESH_TOKEN: "refresh",
            CONF_TOKEN_EXPIRES_AT: time.time() + 3600,
            CONF_USER_ID: USER_ID,
            CONF_DEVICE_UUID: DEVICE_UUID,
            CONF_DEVICE_NAME: "Living room heater",
            CONF_DEVICE_MODEL: "CX5120/11",
        },
    )


def status_message(**props: Any) -> dict[str, Any]:
    """A message as the device publishes it on from_ncp."""
    return {
        "cid": "abcd1234",
        "type": "response",
        "cn": "getPort",
        "data": {"portName": "Status", "properties": props},
    }
