"""Constants for the Philips Air+ Heater (cloud) integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "philips_air_heater"

# ---------------------------------------------------------------------------
# Philips / Versuni cloud
#
# These endpoints and identifiers were reverse-engineered from the Philips Air+
# mobile app by the community (see README for credits). They are not an
# official API and may change without notice.
# ---------------------------------------------------------------------------

API_HOST: Final = "prod.eu-da.iot.versuni.com"
API_BASE: Final = f"https://{API_HOST}/api/da/user/self"
API_USER_SELF: Final = API_BASE
API_DEVICES: Final = f"{API_BASE}/device"
API_SIGNATURE: Final = f"{API_BASE}/signature"

HTTP_USER_AGENT: Final = "okhttp/4.12.0 (Android 14; Pixel 7)"

# Gigya / SAP CDC (Philips home.id account system) used for email + code login
GIGYA_API_KEY: Final = "4_JGZWlP8eQHpEqkvQElolbA"
GIGYA_BASE: Final = "https://cdc.accounts.home.id"
GIGYA_OTP_SEND: Final = f"{GIGYA_BASE}/accounts.auth.otp.email.sendCode"
GIGYA_OTP_LOGIN: Final = f"{GIGYA_BASE}/accounts.auth.otp.email.login"
GIGYA_GET_IDS: Final = f"{GIGYA_BASE}/socialize.getIDs"

OIDC_ISSUER: Final = f"{GIGYA_BASE}/oidc/op/v1.0/{GIGYA_API_KEY}"
OIDC_AUTHORIZE: Final = f"{OIDC_ISSUER}/authorize"
OIDC_AUTHORIZE_CONTINUE: Final = f"{OIDC_ISSUER}/authorize/continue"
OIDC_TOKEN: Final = f"{OIDC_ISSUER}/token"
OIDC_CLIENT_ID: Final = "-XsK7O6iEkLml77yDGDUi0ku"
OIDC_REDIRECT_URI: Final = "com.philips.air://loginredirect"
OIDC_SCOPES: Final = (
    "openid email profile address DI.Account.read DI.Account.write "
    "DI.AccountProfile.read DI.AccountProfile.write DI.AccountGeneralConsent.read "
    "DI.AccountGeneralConsent.write DI.GeneralConsent.read subscriptions "
    "profile_extended consents DI.AccountSubscription.read DI.AccountSubscription.write"
)

MQTT_HOST: Final = "ats.prod.eu-da.iot.versuni.com"
MQTT_PORT: Final = 443
MQTT_PATH: Final = "/mqtt"
MQTT_KEEPALIVE: Final = 60
MQTT_AUTHORIZER: Final = "CustomAuthorizer"
TOPIC_TO_DEVICE: Final = "da_ctrl/{device_id}/to_ncp"
TOPIC_FROM_DEVICE: Final = "da_ctrl/{device_id}/from_ncp"

PORT_STATUS: Final = "Status"
PORT_CONTROL: Final = "Control"
PORT_CONFIG: Final = "Config"

# ---------------------------------------------------------------------------
# Config entry keys
# ---------------------------------------------------------------------------

CONF_ACCESS_TOKEN: Final = "access_token"
CONF_REFRESH_TOKEN: Final = "refresh_token"
CONF_TOKEN_EXPIRES_AT: Final = "token_expires_at"
CONF_USER_ID: Final = "user_id"
CONF_DEVICE_UUID: Final = "device_uuid"
CONF_DEVICE_NAME: Final = "device_name"
CONF_DEVICE_MODEL: Final = "device_model"

# Option: which heating preset the "Heating" switch turns on
CONF_HEATING_PRESET: Final = "heating_preset"

# ---------------------------------------------------------------------------
# Timing
# ---------------------------------------------------------------------------

STATUS_POLL_INTERVAL: Final = timedelta(seconds=60)
MAINTENANCE_INTERVAL: Final = timedelta(minutes=5)
TOKEN_REFRESH_MARGIN: Final = timedelta(minutes=15)
# Mark entities unavailable if nothing was heard from the device for this long
STALE_AFTER: Final = timedelta(minutes=10)

# ---------------------------------------------------------------------------
# Generic device information properties (model-specific ones: see models.py)
# ---------------------------------------------------------------------------

KEY_NAME: Final = "D01S03"
KEY_MODEL_ID: Final = "D01S05"
KEY_SW_VERSION: Final = "D01S12"
KEY_CTN: Final = "ctn"
