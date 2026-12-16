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
    """Stand-in for VersuniLink/ShadowLink that records what is sent."""

    instances: list[FakeLink] = []

    def __init__(self, loop, *args) -> None:
        # VersuniLink(loop, mqtt_id, client_id, on_props, on_conn)
        # ShadowLink(loop, thing_name, on_props, on_conn)
        *ids, self.on_properties, self.on_connection = args
        self.device_mqtt_id = ids[0]
        self.client_id = ids[1] if len(ids) > 1 else None
        self.connected = False
        self.connect_args: tuple = ()
        self.sent: list[dict[str, Any]] = []
        self.status_requests = 0
        FakeLink.instances.append(self)

    def connect(self, *args: Any) -> bool:
        self.connected = True
        self.connect_args = args
        return True

    def disconnect(self) -> None:
        self.connected = False

    def request_status(self) -> bool:
        self.status_requests += 1
        return True

    def set_properties(self, properties: dict[str, Any]) -> bool:
        self.sent.append(properties)
        return True


@pytest.fixture
def fake_link() -> Generator[type[FakeLink]]:
    """Patch both MQTT link types."""
    FakeLink.instances = []
    with (
        patch("custom_components.philips_air_heater.coordinator.VersuniLink", FakeLink),
        patch("custom_components.philips_air_heater.coordinator.ShadowLink", FakeLink),
    ):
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
def mock_mxchip_api() -> Generator[AsyncMock]:
    """Patch the MxChip mqttInfo call used by the coordinator."""
    with patch(
        "custom_components.philips_air_heater.coordinator.MxChipApi.mqtt_info",
        AsyncMock(return_value={"host": "wss://example.invalid/mqtt?sig", "client_id": "cid"}),
    ) as info:
        yield info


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
    """Properties as a link hands them to the coordinator."""
    return props


@pytest.fixture
def mxchip_entry(config_entry: MockConfigEntry) -> MockConfigEntry:
    """A heater on the older MxChip cloud."""
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=config_entry.unique_id,
        title=config_entry.title,
        data={**config_entry.data, "backend": "mxchip", "philips_user_id": f"PHILIPS:{USER_ID}"},
    )
