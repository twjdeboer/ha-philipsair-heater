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
