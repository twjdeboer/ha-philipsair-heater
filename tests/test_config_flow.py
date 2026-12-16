"""Config flow tests."""

from __future__ import annotations

import time
from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.philips_air_heater.api import (
    CloudDevice,
    PhilipsAuthError,
    PhilipsCloudError,
    TokenSet,
)
from custom_components.philips_air_heater.const import DOMAIN

from .conftest import DEVICE_UUID, USER_ID

AUTH = "custom_components.philips_air_heater.config_flow.PhilipsCloudAuth"
API = "custom_components.philips_air_heater.config_flow.PhilipsCloudApi"
TOKENS = TokenSet("access", "refresh", time.time() + 3600)
MXCHIP = "custom_components.philips_air_heater.config_flow.MxChipApi"
DEVICE = CloudDevice(uuid=DEVICE_UUID, name="Heater", model="CX5120/11", backend="mxchip")


async def test_full_flow(hass: HomeAssistant) -> None:
    with (
        patch(f"{AUTH}.request_code", AsyncMock(return_value="vtoken")),
        patch(f"{AUTH}.login_with_code", AsyncMock(side_effect=[PhilipsAuthError("bad"), TOKENS])),
        patch(f"{API}.user_id", AsyncMock(return_value=USER_ID)),
        patch(f"{API}.devices", AsyncMock(return_value=[])),
        patch(f"{AUTH}.philips_user_id", AsyncMock(return_value=f"PHILIPS:{USER_ID}")),
        patch(f"{MXCHIP}.devices", AsyncMock(return_value=[DEVICE])),
        patch("custom_components.philips_air_heater.async_setup_entry", AsyncMock(return_value=True)),
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        assert result["step_id"] == "user"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"email": "someone@example.com"}
        )
        assert result["step_id"] == "code"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "000"})
        assert result["errors"] == {"base": "invalid_code"}
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "123456"})
        assert result["step_id"] == "device"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"device": DEVICE_UUID}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["title"] == "Heater"
        assert result["data"]["refresh_token"] == "refresh"
        assert result["data"]["device_model"] == "CX5120/11"
        assert result["data"]["backend"] == "mxchip"
        assert result["data"]["philips_user_id"] == f"PHILIPS:{USER_ID}"
        assert result["result"].unique_id == DEVICE_UUID


async def test_no_devices(hass: HomeAssistant) -> None:
    with (
        patch(f"{AUTH}.request_code", AsyncMock(return_value="vtoken")),
        patch(f"{AUTH}.login_with_code", AsyncMock(return_value=TOKENS)),
        patch(f"{API}.user_id", AsyncMock(return_value=USER_ID)),
        patch(f"{API}.devices", AsyncMock(side_effect=PhilipsCloudError("boom"))),
        patch(f"{AUTH}.philips_user_id", AsyncMock(return_value=f"PHILIPS:{USER_ID}")),
        patch(f"{MXCHIP}.devices", AsyncMock(return_value=[])),
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"email": "someone@example.com"}
        )
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "1"})
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "no_devices"
