"""Coordinator: keeps credentials fresh, the MQTT link up, and the device state."""

from __future__ import annotations

import asyncio
from datetime import datetime
import logging
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    MxChipApi,
    PhilipsAuthError,
    PhilipsCloudApi,
    PhilipsCloudAuth,
    PhilipsCloudError,
    TokenSet,
    mqtt_client_id,
)
from .const import (
    BACKEND_MXCHIP,
    BACKEND_VERSUNI,
    CONF_ACCESS_TOKEN,
    CONF_BACKEND,
    CONF_DEVICE_MODEL,
    CONF_DEVICE_NAME,
    CONF_DEVICE_UUID,
    CONF_PHILIPS_USER_ID,
    CONF_REFRESH_TOKEN,
    CONF_TOKEN_EXPIRES_AT,
    CONF_USER_ID,
    MAINTENANCE_INTERVAL,
    MXCHIP_RECONNECT_AFTER,
    STALE_AFTER,
    STATUS_POLL_INTERVAL,
    TOKEN_REFRESH_MARGIN,
)
from .models import DEFAULT_MODEL, HeaterModel, model_for
from .mqtt import ShadowLink, VersuniLink

_LOGGER = logging.getLogger(__name__)

type PhilipsHeaterConfigEntry = ConfigEntry[PhilipsHeaterCoordinator]

_MAX_RECONNECT_DELAY = 600


class PhilipsHeaterCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Push-based coordinator for one heater.

    ``data`` holds every property the device has reported, keyed by the raw
    Philips property id (for example ``D03102``).
    """

    config_entry: PhilipsHeaterConfigEntry

    def __init__(self, hass: HomeAssistant, entry: PhilipsHeaterConfigEntry) -> None:
        """Initialize."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=entry.data[CONF_DEVICE_NAME],
            update_interval=None,  # updates are pushed over MQTT
        )
        session = async_get_clientsession(hass)
        self.backend: str = entry.data.get(CONF_BACKEND, BACKEND_VERSUNI)
        self.device_uuid: str = entry.data[CONF_DEVICE_UUID]

        # Versuni cloud: OAuth tokens + signature
        self._auth = PhilipsCloudAuth(session)
        self._api = PhilipsCloudApi(session, entry.data[CONF_ACCESS_TOKEN])
        self._tokens = TokenSet(
            access_token=entry.data[CONF_ACCESS_TOKEN],
            refresh_token=entry.data.get(CONF_REFRESH_TOKEN),
            expires_at=float(entry.data.get(CONF_TOKEN_EXPIRES_AT) or 0),
        )
        self._user_id: str | None = entry.data.get(CONF_USER_ID)
        # MxChip cloud: signed with the Philips account id
        self._mxchip = MxChipApi(session, entry.data.get(CONF_PHILIPS_USER_ID) or "")

        ctn = entry.data.get(CONF_DEVICE_MODEL)
        model = model_for(ctn)
        if model is None:
            _LOGGER.warning(
                "Model %r has no definition yet; using the %s mapping. "
                "Check the diagnostics download to see what the device reports",
                ctn,
                DEFAULT_MODEL.name,
            )
            model = DEFAULT_MODEL
        self.model: HeaterModel = model

        self._link: VersuniLink | ShadowLink | None = None
        self._connected_at: datetime | None = None
        self._connect_lock = asyncio.Lock()
        self._reconnect_delay = 30
        self._reconnect_unsub: CALLBACK_TYPE | None = None
        self._unsubs: list[CALLBACK_TYPE] = []
        self._shutting_down = False
        self.last_message: datetime | None = None
        self.last_command: dict[str, Any] | None = None
        self.data = {}

    # -- lifecycle ------------------------------------------------------------

    async def async_start(self) -> None:
        """Log in, connect, and ask the device for its state."""
        if self.backend == BACKEND_MXCHIP:
            self._link = ShadowLink(
                self.hass.loop, self.device_uuid, self._handle_properties, self._handle_connection
            )
        else:
            await self._async_ensure_token()
            try:
                if not self._user_id:
                    self._user_id = await self._api.user_id()
            except PhilipsAuthError as err:
                raise ConfigEntryAuthFailed(str(err)) from err
            except PhilipsCloudError as err:
                raise UpdateFailed(str(err)) from err
            device_mqtt_id = (
                self.device_uuid if self.device_uuid.startswith("da-") else f"da-{self.device_uuid}"
            )
            self._link = VersuniLink(
                self.hass.loop,
                device_mqtt_id,
                mqtt_client_id(self._user_id, self.device_uuid),
                self._handle_properties,
                self._handle_connection,
            )

        try:
            ok = await self._async_connect()
        except PhilipsAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except PhilipsCloudError as err:
            raise UpdateFailed(str(err)) from err
        if not ok:
            await self.hass.async_add_executor_job(self._link.disconnect)
            raise UpdateFailed("Could not connect to the Philips cloud MQTT broker")

        self._request_status()
        self._unsubs.append(
            async_track_time_interval(self.hass, self._async_poll, STATUS_POLL_INTERVAL)
        )
        self._unsubs.append(
            async_track_time_interval(self.hass, self._async_maintenance, MAINTENANCE_INTERVAL)
        )

    async def async_stop(self) -> None:
        """Disconnect and stop timers."""
        self._shutting_down = True
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._reconnect_unsub:
            self._reconnect_unsub()
            self._reconnect_unsub = None
        if self._link:
            await self.hass.async_add_executor_job(self._link.disconnect)
            self._link = None

    async def _async_connect(self) -> bool:
        """Fetch fresh connection credentials and (re)connect the link.

        Raises ``PhilipsCloudError``/``PhilipsAuthError`` (or, for the Versuni
        cloud, ``ConfigEntryAuthFailed``/``UpdateFailed``) if the credentials
        cannot be obtained.
        """
        assert self._link is not None
        async with self._connect_lock:
            if self.backend == BACKEND_MXCHIP:
                info = await self._mxchip.mqtt_info(self.device_uuid)
                ok = await self.hass.async_add_executor_job(self._link.connect, info)
            else:
                await self._async_ensure_token()
                signature = await self._api.signature()
                ok = await self.hass.async_add_executor_job(
                    self._link.connect, self._tokens.access_token, signature
                )
        if ok:
            self._connected_at = dt_util.utcnow()
        return ok

    # -- tokens (Versuni cloud) -----------------------------------------------

    async def _async_ensure_token(self, force: bool = False) -> bool:
        """Refresh the access token if needed. Returns True if it changed."""
        margin = TOKEN_REFRESH_MARGIN.total_seconds()
        if not force and self._tokens.expires_at - margin > time.time():
            return False
        if not self._tokens.refresh_token:
            raise ConfigEntryAuthFailed("No refresh token; please log in again")
        try:
            self._tokens = await self._auth.refresh(self._tokens.refresh_token)
        except PhilipsAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except PhilipsCloudError as err:
            raise UpdateFailed(str(err)) from err
        self._api.access_token = self._tokens.access_token
        self.hass.config_entries.async_update_entry(
            self.config_entry,
            data={
                **self.config_entry.data,
                CONF_ACCESS_TOKEN: self._tokens.access_token,
                CONF_REFRESH_TOKEN: self._tokens.refresh_token,
                CONF_TOKEN_EXPIRES_AT: self._tokens.expires_at,
            },
        )
        _LOGGER.debug(
            "Access token refreshed, valid until %s",
            dt_util.utc_from_timestamp(self._tokens.expires_at),
        )
        return True

    # -- connection management ------------------------------------------------

    @property
    def connected(self) -> bool:
        """True if the MQTT link is up."""
        return self._link is not None and self._link.connected

    @property
    def device_available(self) -> bool:
        """True if connected and the device reported something recently."""
        if not self.connected or self.last_message is None:
            return False
        if self.data.get("ConnectType") == "Offline" or self.data.get("connected") is False:
            return False
        return dt_util.utcnow() - self.last_message < STALE_AFTER

    @callback
    def _handle_connection(self, connected: bool) -> None:
        if connected:
            self._reconnect_delay = 30
            self._request_status()
        elif not self._shutting_down:
            _LOGGER.warning("Lost connection to the Philips cloud; reconnecting")
            self._schedule_reconnect(5)
        self.async_update_listeners()

    @callback
    def _schedule_reconnect(self, delay: float) -> None:
        if self._reconnect_unsub or self._shutting_down:
            return

        async def _run(_now: datetime) -> None:
            self._reconnect_unsub = None
            await self._async_reconnect()

        self._reconnect_unsub = async_call_later(self.hass, delay, _run)

    async def _async_reconnect(self) -> None:
        if self._link is None or self._shutting_down:
            return
        try:
            ok = await self._async_connect()
        except (ConfigEntryAuthFailed, PhilipsAuthError) as err:
            if self.backend == BACKEND_VERSUNI and isinstance(err, PhilipsAuthError):
                # Access token refused although it should be valid: refresh once
                try:
                    await self._async_ensure_token(force=True)
                    ok = await self._async_connect()
                except (ConfigEntryAuthFailed, PhilipsAuthError):
                    self.config_entry.async_start_reauth(self.hass)
                    return
                except (UpdateFailed, PhilipsCloudError) as err2:
                    _LOGGER.debug("Reconnect failed: %s", err2)
                    ok = False
            else:
                _LOGGER.error("Philips cloud refused the credentials: %s", err)
                self.config_entry.async_start_reauth(self.hass)
                return
        except (UpdateFailed, PhilipsCloudError) as err:
            _LOGGER.debug("Reconnect failed: %s", err)
            ok = False
        if not ok:
            self._backoff_reconnect()

    @callback
    def _backoff_reconnect(self) -> None:
        delay = self._reconnect_delay
        self._reconnect_delay = min(self._reconnect_delay * 2, _MAX_RECONNECT_DELAY)
        _LOGGER.debug("Retrying connection in %ss", delay)
        self._schedule_reconnect(delay)

    async def _async_poll(self, _now: datetime) -> None:
        """Ask for fresh status (temperature is not always pushed)."""
        self._request_status()

    async def _async_maintenance(self, now: datetime) -> None:
        """Keep credentials fresh so a reconnect never has to wait for them."""
        if self.backend == BACKEND_VERSUNI:
            try:
                await self._async_ensure_token()
            except ConfigEntryAuthFailed:
                self.config_entry.async_start_reauth(self.hass)
            except UpdateFailed as err:
                _LOGGER.debug("Token refresh failed, will retry: %s", err)
        elif (
            self._link is not None
            and self._link.connected
            and self._connected_at is not None
            and now - self._connected_at > MXCHIP_RECONNECT_AFTER
        ):
            # The pre-signed URL expires after about an hour: reconnect in time
            _LOGGER.debug("Renewing the MQTT connection before its URL expires")
            await self._async_reconnect()
        if self._link and not self._link.connected:
            self._schedule_reconnect(1)
        self.async_update_listeners()

    @callback
    def _request_status(self) -> None:
        if self._link and self._link.connected:
            self._link.request_status()

    # -- incoming data --------------------------------------------------------

    @callback
    def _handle_properties(self, properties: dict[str, Any]) -> None:
        self.data.update(properties)
        self.last_message = dt_util.utcnow()
        self.async_set_updated_data(self.data)

    # -- commands -------------------------------------------------------------

    async def async_send(self, properties: dict[str, Any]) -> None:
        """Write properties to the device and update state optimistically."""
        if self._link is None or not self._link.connected:
            raise HomeAssistantError("Not connected to the Philips cloud")
        if not self._link.set_properties(properties):
            raise HomeAssistantError("Sending the command to the Philips cloud failed")
        self.last_command = properties
        self.data.update(properties)
        self.async_set_updated_data(self.data)

        # Ask for the real state shortly after the device has applied it
        async def _confirm(_now: datetime) -> None:
            self._request_status()

        async_call_later(self.hass, 3, _confirm)

    @property
    def token_expires(self) -> datetime:
        """When the current OAuth access token expires."""
        return dt_util.utc_from_timestamp(self._tokens.expires_at)

    def diagnostics_snapshot(self) -> dict[str, Any]:
        """State for the diagnostics download."""
        return {
            "backend": self.backend,
            "model_definition": self.model.name,
            "connected": self.connected,
            "connected_at": self._connected_at.isoformat() if self._connected_at else None,
            "last_message": self.last_message.isoformat() if self.last_message else None,
            "token_expires": self.token_expires.isoformat(),
            "last_command": self.last_command,
            "properties": dict(self.data),
        }
