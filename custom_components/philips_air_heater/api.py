"""Philips Air+ cloud: login (email + one-time code) and REST calls.

The login works in three stages:

1. Gigya (SAP CDC, the Philips home.id account system) sends a one-time code
   to the account's email address and trades it for a Gigya session token.
2. That session token is turned into an OAuth2 authorization code for the
   Philips Air+ app's OIDC client (``prompt=none``, PKCE), which is exchanged
   for an access token and a refresh token.
3. The access token is used against the Versuni IoT REST API to list devices
   and to fetch the signature that authorizes the MQTT connection.

Based on the work in ShorMeneses/philips-airplus-homeassistant (MIT), whose
email login is in turn adapted from renaudallard/homeassistant_philips_homeid.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import hashlib
import hmac
import json
import logging
import secrets
import time
from typing import Any
from urllib.parse import parse_qs, quote, urlencode, urlparse

import aiohttp

from .const import (
    API_DEVICES,
    API_SIGNATURE,
    API_USER_SELF,
    BACKEND_MXCHIP,
    BACKEND_VERSUNI,
    GIGYA_API_KEY,
    GIGYA_GET_IDS,
    GIGYA_OTP_LOGIN,
    GIGYA_OTP_SEND,
    HTTP_USER_AGENT,
    MXCHIP_APP_ID,
    MXCHIP_DEVICE_LIST,
    MXCHIP_GET_TOKEN,
    MXCHIP_HMAC_SECRET,
    MXCHIP_MQTT_INFO,
    MXCHIP_SERVER_TIME,
    MXCHIP_USER_AGENT,
    OIDC_AUTHORIZE,
    OIDC_AUTHORIZE_CONTINUE,
    OIDC_CLIENT_ID,
    OIDC_ISSUER,
    OIDC_REDIRECT_URI,
    OIDC_SCOPES,
    OIDC_TOKEN,
)

_LOGGER = logging.getLogger(__name__)

_TIMEOUT = aiohttp.ClientTimeout(total=30)
_REDIRECTS = (301, 302, 303, 307, 308)


class PhilipsCloudError(Exception):
    """Generic error talking to the Philips cloud."""


class PhilipsAuthError(PhilipsCloudError):
    """The credentials are invalid or expired; the user must log in again."""


@dataclass
class TokenSet:
    """OAuth tokens for the Philips Air+ cloud."""

    access_token: str
    refresh_token: str | None
    expires_at: float  # unix timestamp
    id_token: str | None = None

    @classmethod
    def from_response(cls, data: dict[str, Any], old_refresh: str | None = None) -> TokenSet:
        """Build from a token endpoint response."""
        access = data.get("access_token")
        if not access:
            raise PhilipsAuthError(
                f"Token response without access_token: {data.get('error_description') or data.get('error')}"
            )
        if data.get("exp"):
            expires_at = float(data["exp"])
        else:
            expires_at = time.time() + float(data.get("expires_in") or 3600)
        return cls(
            access_token=access,
            refresh_token=data.get("refresh_token") or old_refresh,
            expires_at=expires_at,
            id_token=data.get("id_token"),
        )


def jwt_claims(token: str | None) -> dict[str, Any]:
    """Decode a JWT's payload without verifying it (only used to read ``sub``)."""
    if not token or token.count(".") != 2:
        return {}
    payload = token.split(".")[1]
    try:
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (ValueError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def philips_user_id(sub: str | None) -> str | None:
    """Philips account id in the ``PHILIPS:<uuid>`` form the MxChip API expects."""
    if not sub:
        return None
    return sub if sub.startswith("PHILIPS:") else f"PHILIPS:{sub}"


@dataclass
class CloudDevice:
    """A device as listed by the cloud."""

    uuid: str
    name: str
    model: str
    backend: str = BACKEND_VERSUNI
    raw: dict[str, Any] = field(repr=False, default_factory=dict)

    @property
    def mqtt_id(self) -> str:
        """The thing name used in MQTT topics."""
        return self.uuid if self.uuid.startswith("da-") else f"da-{self.uuid}"

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> CloudDevice:
        """Build from a device list entry."""
        uuid = str(data.get("uuid") or data.get("id") or "")
        name = (
            data.get("name")
            or data.get("deviceName")
            or data.get("friendlyName")
            or f"Philips {uuid[:8]}"
        )
        model = str(
            data.get("ctn")
            or data.get("modelId")
            or data.get("model")
            or data.get("type")
            or data.get("deviceType")
            or ""
        )
        return cls(uuid=uuid, name=str(name), model=model, raw=data)

    @classmethod
    def from_mxchip(cls, data: dict[str, Any]) -> CloudDevice:
        """Build from an MxChip device list entry."""
        info = data.get("device_info") or {}
        device_id = str(data.get("device_id") or info.get("device_id") or "")
        name = info.get("name") or info.get("device_alias") or f"Philips {device_id[:8]}"
        model = str(info.get("modelid") or info.get("type") or "")
        return cls(uuid=device_id, name=str(name), model=model, backend=BACKEND_MXCHIP, raw=data)


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    return verifier, challenge


async def _json(resp: aiohttp.ClientResponse) -> Any:
    text = await resp.text()
    try:
        return json.loads(text)
    except json.JSONDecodeError as err:
        raise PhilipsCloudError(
            f"Unexpected non-JSON response (HTTP {resp.status}) from {resp.url.host}"
        ) from err


class PhilipsCloudAuth:
    """Email + one-time-code login, and token refresh."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        """Initialize."""
        self._session = session

    async def request_code(self, email: str) -> str:
        """Ask Philips to email a one-time code. Returns the vToken for verification."""
        try:
            async with self._session.post(
                GIGYA_OTP_SEND,
                data={"email": email.strip(), "apiKey": GIGYA_API_KEY, "format": "json"},
                timeout=_TIMEOUT,
            ) as resp:
                data = await _json(resp)
        except aiohttp.ClientError as err:
            raise PhilipsCloudError(f"Cannot reach Philips account service: {err}") from err

        if data.get("errorCode", -1) != 0:
            raise PhilipsAuthError(
                f"Sending the code failed: {data.get('errorMessage', 'unknown error')} "
                f"(code {data.get('errorCode')})"
            )
        vtoken = data.get("vToken")
        if not vtoken:
            raise PhilipsCloudError("No vToken in response")
        return str(vtoken)

    async def login_with_code(self, email: str, code: str, vtoken: str) -> TokenSet:
        """Verify the one-time code and obtain OAuth tokens."""
        try:
            async with self._session.post(
                GIGYA_OTP_LOGIN,
                data={
                    "email": email.strip(),
                    "code": code.strip(),
                    "vToken": vtoken,
                    "apiKey": GIGYA_API_KEY,
                    "format": "json",
                },
                timeout=_TIMEOUT,
            ) as resp:
                data = await _json(resp)
        except aiohttp.ClientError as err:
            raise PhilipsCloudError(f"Cannot reach Philips account service: {err}") from err

        error_code = data.get("errorCode", -1)
        if error_code == 206001:
            raise PhilipsAuthError(
                "This email is not a fully registered Philips account. "
                "Log in once in the Philips Air+ app, then try again."
            )
        if error_code != 0:
            raise PhilipsAuthError(
                f"Code verification failed: {data.get('errorMessage', 'unknown error')}"
            )
        login_token = (data.get("sessionInfo") or {}).get("cookieValue")
        if not login_token:
            raise PhilipsCloudError("No session token in login response")

        return await self._session_to_tokens(login_token)

    async def _session_to_tokens(self, login_token: str) -> TokenSet:
        """Trade a Gigya session token for OAuth tokens (no browser needed)."""
        verifier, challenge = _pkce_pair()
        try:
            # 1. /authorize with prompt=none -> redirect carrying a context JWT
            params = {
                "client_id": OIDC_CLIENT_ID,
                "response_type": "code",
                "redirect_uri": OIDC_REDIRECT_URI,
                "scope": OIDC_SCOPES,
                "state": secrets.token_urlsafe(16),
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "prompt": "none",
            }
            async with self._session.get(
                f"{OIDC_AUTHORIZE}?{urlencode(params)}",
                allow_redirects=False,
                timeout=_TIMEOUT,
            ) as resp:
                if resp.status not in _REDIRECTS:
                    raise PhilipsCloudError(f"/authorize returned HTTP {resp.status}")
                location = resp.headers.get("Location", "")
            context = (parse_qs(urlparse(location).query).get("context") or [""])[0]
            if not context:
                raise PhilipsCloudError("/authorize did not return a login context")

            # 2. gmid ticket
            async with self._session.post(
                GIGYA_GET_IDS,
                data={"APIKey": GIGYA_API_KEY, "includeTicket": "true", "format": "json"},
                timeout=_TIMEOUT,
            ) as resp:
                ids = await _json(resp)
            gmid_ticket = ids.get("gmidTicket")
            if not gmid_ticket:
                raise PhilipsCloudError(
                    f"socialize.getIDs returned no ticket: {ids.get('errorMessage')}"
                )

            # 3. /authorize/continue -> redirect carrying the authorization code
            params = {
                "context": context,
                "login_token": login_token,
                "gmidTicket": gmid_ticket,
                "client_id": OIDC_CLIENT_ID,
            }
            async with self._session.get(
                f"{OIDC_AUTHORIZE_CONTINUE}?{urlencode(params)}",
                allow_redirects=False,
                timeout=_TIMEOUT,
            ) as resp:
                if resp.status not in _REDIRECTS:
                    raise PhilipsCloudError(f"/authorize/continue returned HTTP {resp.status}")
                location = resp.headers.get("Location", "")
            query = parse_qs(urlparse(location).query)
            if query.get("errorMessage"):
                raise PhilipsAuthError(query["errorMessage"][0])
            code = (query.get("code") or [""])[0]
            if not code:
                raise PhilipsCloudError("No authorization code returned")

            # 4. code -> tokens
            async with self._session.post(
                OIDC_TOKEN,
                data={
                    "client_id": OIDC_CLIENT_ID,
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": OIDC_REDIRECT_URI,
                    "code_verifier": verifier,
                },
                timeout=_TIMEOUT,
            ) as resp:
                data = await _json(resp)
        except aiohttp.ClientError as err:
            raise PhilipsCloudError(f"Cannot reach Philips account service: {err}") from err

        return TokenSet.from_response(data)

    async def philips_user_id(self, tokens: TokenSet) -> str | None:
        """Find the Philips account id: from the tokens, else the userinfo endpoint."""
        for token in (tokens.id_token, tokens.access_token):
            if user := philips_user_id(jwt_claims(token).get("sub")):
                return user
        try:
            async with self._session.get(
                f"{OIDC_ISSUER}/userinfo",
                headers={"Authorization": f"Bearer {tokens.access_token}"},
                timeout=_TIMEOUT,
            ) as resp:
                if resp.status != 200:
                    _LOGGER.debug("userinfo returned HTTP %s", resp.status)
                    return None
                data = await _json(resp)
        except (aiohttp.ClientError, PhilipsCloudError) as err:
            _LOGGER.debug("userinfo failed: %s", err)
            return None
        return philips_user_id(data.get("sub") if isinstance(data, dict) else None)

    async def refresh(self, refresh_token: str) -> TokenSet:
        """Use the refresh token to get a new access token."""
        try:
            async with self._session.post(
                OIDC_TOKEN,
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                    "client_id": OIDC_CLIENT_ID,
                },
                headers={"User-Agent": HTTP_USER_AGENT, "Accept": "application/json"},
                timeout=_TIMEOUT,
            ) as resp:
                status = resp.status
                data = await _json(resp)
        except aiohttp.ClientError as err:
            raise PhilipsCloudError(f"Token refresh failed: {err}") from err

        if status in (400, 401) and data.get("error") in (
            "invalid_grant",
            "invalid_token",
            "unauthorized_client",
        ):
            raise PhilipsAuthError(f"Refresh token rejected: {data.get('error')}")
        if status != 200:
            raise PhilipsCloudError(f"Token refresh failed: HTTP {status}")
        return TokenSet.from_response(data, old_refresh=refresh_token)


class PhilipsCloudApi:
    """REST calls that need an access token."""

    def __init__(self, session: aiohttp.ClientSession, access_token: str) -> None:
        """Initialize."""
        self._session = session
        self.access_token = access_token

    async def _get(self, url: str) -> Any:
        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Accept": "application/json",
            "User-Agent": HTTP_USER_AGENT,
        }
        try:
            async with self._session.get(url, headers=headers, timeout=_TIMEOUT) as resp:
                if resp.status in (401, 403):
                    raise PhilipsAuthError(f"Access denied (HTTP {resp.status})")
                if resp.status != 200:
                    raise PhilipsCloudError(f"HTTP {resp.status} from {url}")
                return await _json(resp)
        except aiohttp.ClientError as err:
            raise PhilipsCloudError(f"Cannot reach Philips cloud: {err}") from err

    async def user_id(self) -> str:
        """Return the cloud user id."""
        data = await self._get(API_USER_SELF)
        user_id = data.get("id") if isinstance(data, dict) else None
        if not user_id:
            raise PhilipsCloudError("No user id in response")
        return str(user_id)

    async def signature(self) -> str:
        """Return the signature used to authorize the MQTT connection."""
        data = await self._get(API_SIGNATURE)
        sig = data.get("signature") if isinstance(data, dict) else None
        if not sig:
            raise PhilipsCloudError("No signature in response")
        return str(sig)

    async def devices(self) -> list[CloudDevice]:
        """List devices registered to the account."""
        data = await self._get(API_DEVICES)
        items: list[Any] = []
        if isinstance(data, list):
            items = data
        elif isinstance(data, dict):
            if isinstance(data.get("devices"), list):
                items = data["devices"]
            else:
                for value in data.values():
                    if isinstance(value, list) and any(
                        isinstance(i, dict) and i.get("uuid") for i in value
                    ):
                        items = value
                        break
        devices = [CloudDevice.from_api(i) for i in items if isinstance(i, dict)]
        _LOGGER.debug("Cloud devices: %s", devices)
        return [d for d in devices if d.uuid]


def mxchip_signature(timestamp: str, username: str, app_id: str = MXCHIP_APP_ID) -> str:
    """Request signature for the MxChip token endpoint (double HMAC-SHA256)."""
    params = f"app_id={app_id}&timestamp={timestamp}&username={quote(username, safe='')}"
    first = hmac.new(MXCHIP_HMAC_SECRET.encode(), params.encode(), hashlib.sha256).hexdigest()
    return hmac.new(username.encode(), first.encode(), hashlib.sha256).hexdigest()


class MxChipApi:
    """The older Air+ cloud used by "v3" devices such as the CX5120 heater.

    Requests are authorized with a token obtained by signing the Philips
    account id; the token is valid for about a week.
    """

    def __init__(self, session: aiohttp.ClientSession, user_id: str) -> None:
        """Initialize with the ``PHILIPS:<uuid>`` account id."""
        self._session = session
        self.user_id = philips_user_id(user_id) or user_id
        self._token: str | None = None
        self._token_exp = 0.0

    @property
    def _headers(self) -> dict[str, str]:
        return {"User-Agent": MXCHIP_USER_AGENT, "Accept": "application/json"}

    async def _call(self, method: str, url: str, **kwargs: Any) -> Any:
        try:
            async with self._session.request(method, url, timeout=_TIMEOUT, **kwargs) as resp:
                status = resp.status
                data = await _json(resp)
        except aiohttp.ClientError as err:
            raise PhilipsCloudError(f"Cannot reach Philips cloud ({url}): {err}") from err
        meta = data.get("meta") if isinstance(data, dict) else None
        if status in (401, 403):
            raise PhilipsAuthError(f"Access denied by {url}: {meta}")
        if status != 200 or not isinstance(meta, dict) or meta.get("code") != 0:
            raise PhilipsCloudError(f"{url} failed: HTTP {status}, {meta}")
        return data.get("data")

    async def token(self) -> str:
        """Return a valid API token, fetching a new one when needed."""
        if self._token and self._token_exp - 300 > time.time():
            return self._token
        server_time = await self._call("GET", MXCHIP_SERVER_TIME, headers=self._headers)
        timestamp = str(server_time["timestamp1"])
        data = await self._call(
            "POST",
            MXCHIP_GET_TOKEN,
            headers={**self._headers, "signature": mxchip_signature(timestamp, self.user_id)},
            json={"timestamp": timestamp, "username": self.user_id, "app_id": MXCHIP_APP_ID},
        )
        self._token = str(data["token"])
        self._token_exp = float(jwt_claims(self._token).get("exp") or time.time() + 86400)
        return self._token

    async def _authorized(self, method: str, url: str, **kwargs: Any) -> Any:
        headers = {**self._headers, "Authorization": f"jwt {await self.token()}"}
        return await self._call(method, url, headers=headers, **kwargs)

    async def devices(self) -> list[CloudDevice]:
        """Devices bound to the account."""
        data = await self._authorized("GET", MXCHIP_DEVICE_LIST)
        devices = [CloudDevice.from_mxchip(d) for d in (data or []) if isinstance(d, dict)]
        _LOGGER.debug("MxChip devices: %s", devices)
        return [d for d in devices if d.uuid]

    async def mqtt_info(self, device_id: str) -> dict[str, Any]:
        """Pre-signed MQTT connection info for one device (valid about an hour)."""
        data = await self._authorized("POST", MXCHIP_MQTT_INFO, json={"device_id": [device_id]})
        infos = (data or {}).get("mqttinfos") or []
        for info in infos:
            if isinstance(info, dict) and info.get("device_id") in (device_id, None):
                return info
        raise PhilipsCloudError(f"No MQTT info returned for device {device_id}")


def mqtt_client_id(user_id: str, device_uuid: str) -> str:
    """Client id for the MQTT connection.

    The Air+ app uses ``<user>_<device>``; AWS IoT drops the older connection
    when two clients share an id, so a ``_ha`` suffix keeps the app and
    Home Assistant from kicking each other off.
    """
    uuid = device_uuid[3:] if device_uuid.startswith("da-") else device_uuid
    user = user_id.strip()
    if len(user) == 32 and "-" not in user:
        user = f"{user[0:8]}-{user[8:12]}-{user[12:16]}-{user[16:20]}-{user[20:32]}"
    return f"{user}_{uuid}_ha"
