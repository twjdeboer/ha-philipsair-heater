"""Config flow: email + one-time code login, then pick the heater."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_EMAIL
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
import voluptuous as vol

from .api import (
    CloudDevice,
    MxChipApi,
    PhilipsAuthError,
    PhilipsCloudApi,
    PhilipsCloudAuth,
    PhilipsCloudError,
    TokenSet,
)
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_BACKEND,
    CONF_DEVICE_MODEL,
    CONF_DEVICE_NAME,
    CONF_DEVICE_UUID,
    CONF_HEATING_PRESET,
    CONF_PHILIPS_USER_ID,
    CONF_REFRESH_TOKEN,
    CONF_TOKEN_EXPIRES_AT,
    CONF_USER_ID,
    DOMAIN,
)
from .models import DEFAULT_MODEL, model_for

_LOGGER = logging.getLogger(__name__)

CONF_CODE = "code"
CONF_DEVICE = "device"


class PhilipsHeaterConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize."""
        self._email: str | None = None
        self._vtoken: str | None = None
        self._tokens: TokenSet | None = None
        self._user_id: str | None = None
        self._philips_user_id: str | None = None
        self._devices: list[CloudDevice] = []

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: Any) -> PhilipsHeaterOptionsFlow:
        """Options flow."""
        return PhilipsHeaterOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the Philips account email and send a code."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._email = user_input[CONF_EMAIL].strip()
            try:
                self._vtoken = await PhilipsCloudAuth(
                    async_get_clientsession(self.hass)
                ).request_code(self._email)
            except PhilipsAuthError as err:
                _LOGGER.warning("Sending code failed: %s", err)
                errors["base"] = "send_code_failed"
            except PhilipsCloudError as err:
                _LOGGER.warning("Cannot reach Philips: %s", err)
                errors["base"] = "cannot_connect"
            else:
                return await self.async_step_code()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {vol.Required(CONF_EMAIL, default=self._email or ""): str}
            ),
            errors=errors,
        )

    async def async_step_code(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Verify the emailed code."""
        errors: dict[str, str] = {}
        if user_input is not None:
            assert self._email and self._vtoken
            session = async_get_clientsession(self.hass)
            auth = PhilipsCloudAuth(session)
            try:
                self._tokens = await auth.login_with_code(
                    self._email, user_input[CONF_CODE], self._vtoken
                )
            except PhilipsAuthError as err:
                _LOGGER.warning("Login failed: %s", err)
                errors["base"] = "invalid_code"
            except PhilipsCloudError as err:
                _LOGGER.warning("Cannot reach Philips: %s", err)
                errors["base"] = "cannot_connect"
            else:
                self._philips_user_id = await auth.philips_user_id(self._tokens)
                self._devices = await self._async_discover(session)
                if self.source == "reauth":
                    return self._finish_reauth()
                if not self._devices:
                    return self.async_abort(reason="no_devices")
                return await self.async_step_device()

        return self.async_show_form(
            step_id="code",
            data_schema=vol.Schema({vol.Required(CONF_CODE): str}),
            errors=errors,
            description_placeholders={"email": self._email or ""},
        )

    async def _async_discover(self, session: Any) -> list[CloudDevice]:
        """List devices in both Philips Air+ clouds.

        Newer devices live in the Versuni cloud; "v3" devices such as the
        CX5120 heater live in the older MxChip cloud.
        """
        assert self._tokens
        devices: list[CloudDevice] = []
        api = PhilipsCloudApi(session, self._tokens.access_token)
        try:
            self._user_id = await api.user_id()
            found = await api.devices()
            _LOGGER.debug("Versuni cloud: %d device(s)", len(found))
            devices.extend(found)
        except PhilipsCloudError as err:
            _LOGGER.warning("Listing devices in the Versuni cloud failed: %s", err)

        if self._philips_user_id:
            try:
                found = await MxChipApi(session, self._philips_user_id).devices()
                _LOGGER.debug("MxChip cloud: %d device(s)", len(found))
                devices.extend(found)
            except PhilipsCloudError as err:
                _LOGGER.warning("Listing devices in the MxChip cloud failed: %s", err)
        else:
            _LOGGER.warning(
                "Could not determine the Philips account id; skipping the MxChip cloud"
            )
        if not devices:
            _LOGGER.warning(
                "No devices found in either Philips cloud (account id known: %s)",
                bool(self._philips_user_id),
            )
        return devices

    async def async_step_device(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick the heater."""
        if user_input is not None:
            device = next(d for d in self._devices if d.uuid == user_input[CONF_DEVICE])
            await self.async_set_unique_id(device.uuid)
            self._abort_if_unique_id_configured()
            assert self._tokens
            return self.async_create_entry(
                title=device.name,
                data={
                    CONF_EMAIL: self._email,
                    CONF_ACCESS_TOKEN: self._tokens.access_token,
                    CONF_REFRESH_TOKEN: self._tokens.refresh_token,
                    CONF_TOKEN_EXPIRES_AT: self._tokens.expires_at,
                    CONF_USER_ID: self._user_id,
                    CONF_PHILIPS_USER_ID: self._philips_user_id,
                    CONF_BACKEND: device.backend,
                    CONF_DEVICE_UUID: device.uuid,
                    CONF_DEVICE_NAME: device.name,
                    CONF_DEVICE_MODEL: device.model,
                },
            )

        configured = self._async_current_ids()
        options = [
            {"value": d.uuid, "label": f"{d.name} ({d.model})" if d.model else d.name}
            for d in self._devices
            if d.uuid not in configured
        ]
        if not options:
            return self.async_abort(reason="already_configured")
        return self.async_show_form(
            step_id="device",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_DEVICE): SelectSelector(
                        SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST)
                    )
                }
            ),
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Start re-authentication."""
        self._email = entry_data.get(CONF_EMAIL)
        return await self.async_step_user()

    def _finish_reauth(self) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        assert self._tokens
        return self.async_update_reload_and_abort(
            entry,
            data_updates={
                CONF_EMAIL: self._email,
                CONF_ACCESS_TOKEN: self._tokens.access_token,
                CONF_REFRESH_TOKEN: self._tokens.refresh_token,
                CONF_TOKEN_EXPIRES_AT: self._tokens.expires_at,
                CONF_USER_ID: self._user_id or entry.data.get(CONF_USER_ID),
                CONF_PHILIPS_USER_ID: self._philips_user_id
                or entry.data.get(CONF_PHILIPS_USER_ID),
            },
        )


class PhilipsHeaterOptionsFlow(OptionsFlow):
    """Options: which preset the Heating switch uses."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Manage options."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        model = model_for(self.config_entry.data.get(CONF_DEVICE_MODEL)) or DEFAULT_MODEL
        current = self.config_entry.options.get(
            CONF_HEATING_PRESET, model.default_heating_preset
        )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HEATING_PRESET, default=current): SelectSelector(
                        SelectSelectorConfig(
                            options=list(model.heating_presets),
                            translation_key=CONF_HEATING_PRESET,
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )
