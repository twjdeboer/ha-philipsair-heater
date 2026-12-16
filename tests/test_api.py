"""Login flow against mocked HTTP."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.philips_air_heater.api import (
    PhilipsAuthError,
    PhilipsCloudApi,
    PhilipsCloudAuth,
)
from custom_components.philips_air_heater.const import (
    API_DEVICES,
    GIGYA_GET_IDS,
    GIGYA_OTP_LOGIN,
    GIGYA_OTP_SEND,
    OIDC_AUTHORIZE,
    OIDC_AUTHORIZE_CONTINUE,
    OIDC_TOKEN,
)


async def test_email_code_login(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(GIGYA_OTP_SEND, json={"errorCode": 0, "vToken": "vt"})
    aioclient_mock.post(
        GIGYA_OTP_LOGIN, json={"errorCode": 0, "sessionInfo": {"cookieValue": "login"}}
    )
    aioclient_mock.get(
        OIDC_AUTHORIZE,
        status=302,
        headers={"Location": "https://example.invalid/login?context=ctx"},
    )
    aioclient_mock.post(GIGYA_GET_IDS, json={"errorCode": 0, "gmidTicket": "gt"})
    aioclient_mock.get(
        OIDC_AUTHORIZE_CONTINUE,
        status=302,
        headers={"Location": "com.philips.air://loginredirect?code=abc"},
    )
    aioclient_mock.post(
        OIDC_TOKEN,
        json={"access_token": "at", "refresh_token": "rt", "expires_in": 3600},
    )

    auth = PhilipsCloudAuth(async_get_clientsession(hass))
    vtoken = await auth.request_code("someone@example.com")
    tokens = await auth.login_with_code("someone@example.com", "123456", vtoken)
    assert tokens.access_token == "at"
    assert tokens.refresh_token == "rt"


async def test_wrong_code(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(GIGYA_OTP_LOGIN, json={"errorCode": 403042, "errorMessage": "Invalid"})
    auth = PhilipsCloudAuth(async_get_clientsession(hass))
    with pytest.raises(PhilipsAuthError):
        await auth.login_with_code("someone@example.com", "000", "vt")


async def test_refresh_rejected(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(OIDC_TOKEN, status=400, json={"error": "invalid_grant"})
    with pytest.raises(PhilipsAuthError):
        await PhilipsCloudAuth(async_get_clientsession(hass)).refresh("old")


async def test_device_list(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(
        API_DEVICES,
        json={"devices": [{"uuid": "u1", "name": "Heater", "ctn": "CX5120/11"}]},
    )
    devices = await PhilipsCloudApi(async_get_clientsession(hass), "at").devices()
    assert [(d.uuid, d.model) for d in devices] == [("u1", "CX5120/11")]


async def test_mxchip_api(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    from custom_components.philips_air_heater.api import MxChipApi
    from custom_components.philips_air_heater.const import (
        MXCHIP_DEVICE_LIST,
        MXCHIP_GET_TOKEN,
        MXCHIP_MQTT_INFO,
        MXCHIP_SERVER_TIME,
    )

    ok = {"code": 0, "message": "ok"}
    aioclient_mock.get(MXCHIP_SERVER_TIME, json={"data": {"timestamp1": 1767670901}, "meta": ok})
    aioclient_mock.post(MXCHIP_GET_TOKEN, json={"data": {"token": "a.e30.b"}, "meta": ok})
    aioclient_mock.get(
        MXCHIP_DEVICE_LIST,
        json={
            "data": [
                {
                    "device_id": "dev1",
                    "device_info": {"name": "Heater", "modelid": "CX5120/11"},
                }
            ],
            "meta": ok,
        },
    )
    aioclient_mock.post(
        MXCHIP_MQTT_INFO,
        json={
            "data": {
                "mqttinfos": [
                    {"host": "wss://h/mqtt?x", "client_id": "c", "device_id": "dev1"}
                ]
            },
            "meta": ok,
        },
    )
    api = MxChipApi(async_get_clientsession(hass), "abc")
    assert api.user_id == "PHILIPS:abc"
    devices = await api.devices()
    assert [(d.uuid, d.model, d.backend) for d in devices] == [("dev1", "CX5120/11", "mxchip")]
    info = await api.mqtt_info("dev1")
    assert info["client_id"] == "c"

    token_call = next(c for c in aioclient_mock.mock_calls if str(c[1]) == MXCHIP_GET_TOKEN)
    assert token_call[2]["username"] == "PHILIPS:abc"
    assert token_call[2]["timestamp"] == "1767670901"
    # token is cached: one getToken call for two requests
    assert sum(str(c[1]) == MXCHIP_GET_TOKEN for c in aioclient_mock.mock_calls) == 1


async def test_mxchip_error_code(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    from custom_components.philips_air_heater.api import MxChipApi, PhilipsCloudError
    from custom_components.philips_air_heater.const import MXCHIP_SERVER_TIME

    aioclient_mock.get(MXCHIP_SERVER_TIME, json={"meta": {"code": 1, "message": "nope"}})
    with pytest.raises(PhilipsCloudError):
        await MxChipApi(async_get_clientsession(hass), "abc").devices()
