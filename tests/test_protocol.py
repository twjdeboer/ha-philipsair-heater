"""Pure-function tests: models, message parsing, ids."""

from __future__ import annotations

import json

from custom_components.philips_air_heater.api import CloudDevice, TokenSet, mqtt_client_id
from custom_components.philips_air_heater.models import CX5120, model_for
from custom_components.philips_air_heater.mqtt import (
    build_command,
    extract_port_data,
    split_payload,
)


def test_model_lookup() -> None:
    assert model_for("CX5120/11") is CX5120
    assert model_for("cx5120/10") is CX5120
    assert model_for("AC0650/10") is None
    assert model_for(None) is None


def test_cx5120_presets_and_values() -> None:
    data = {"D03102": 1, "D0310A": 3, "D0310C": 0, "D03224": 205, "D0313F": 68}
    assert CX5120.preset_for(data) == "auto"
    assert CX5120.room_temperature(data) == 20.5
    assert CX5120.level_for(data) == "low"
    assert CX5120.preset_for({**data, "D0310C": 65}) == "high"
    assert CX5120.preset_for({**data, "D0310A": 1, "D0310C": -127}) == "ventilation"
    assert CX5120.preset_for({**data, "D0310C": 99}) is None
    assert CX5120.level_for({**data, "D03102": 0}) == "off"
    assert CX5120.room_temperature({}) is None


def test_split_concatenated_payload() -> None:
    a = {"data": {"portName": "Status", "properties": {"D03102": 1}}}
    b = {"data": {"portName": "Config", "properties": {"ctn": "CX5120/11"}}}
    assert split_payload(json.dumps(a) + "\n" + json.dumps(b)) == [a, b]


def test_extract_port_data_shapes() -> None:
    single = {"data": {"portName": "Status", "properties": {"D03102": 1}}}
    assert extract_port_data(single) == [("Status", {"D03102": 1})]
    multi = {
        "data": [
            {"portName": "Status", "properties": {"D03102": 1}},
            {"portName": "filtRd", "properties": {}},
        ]
    }
    assert extract_port_data(multi) == [("Status", {"D03102": 1})]
    assert extract_port_data({"state": {}}) == []


def test_build_command() -> None:
    cmd = json.loads(build_command("setPort", "Control", {"D03102": 1}))
    assert cmd["cn"] == "setPort"
    assert cmd["type"] == "command"
    assert cmd["ct"] == "mobile"
    assert cmd["data"] == {"portName": "Control", "properties": {"D03102": 1}}
    assert cmd["time"].endswith("Z")


def test_mqtt_client_id() -> None:
    assert (
        mqtt_client_id("87654321-dddd-eeee-ffff-ba0987654321", "da-1234")
        == "87654321-dddd-eeee-ffff-ba0987654321_1234_ha"
    )
    assert mqtt_client_id("0" * 32, "x").startswith("00000000-0000-0000-0000-000000000000_x")


def test_cloud_device_parsing() -> None:
    dev = CloudDevice.from_api({"uuid": "abc", "name": "Heater", "ctn": "CX5120/11"})
    assert dev.mqtt_id == "da-abc"
    assert dev.model == "CX5120/11"


def test_token_set() -> None:
    tokens = TokenSet.from_response({"access_token": "a", "expires_in": 60}, old_refresh="r")
    assert tokens.refresh_token == "r"
    assert tokens.access_token == "a"


# --- MxChip cloud / shadow -------------------------------------------------

import asyncio  # noqa: E402
import base64  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from custom_components.philips_air_heater.api import (  # noqa: E402
    jwt_claims,
    mxchip_signature,
    philips_user_id,
)
from custom_components.philips_air_heater.mqtt import (  # noqa: E402
    ShadowLink,
    ncp_properties,
    shadow_reported,
)


def test_mxchip_signature_matches_app_capture() -> None:
    # Published test vector captured from the Air+ app on an Android emulator
    # (node-red-contrib-philips-airplus, docs/api-reverse-engineered.md). It is
    # the only check against the real app, so the emulator's install id stays.
    assert (
        mxchip_signature("1767670901", "ahc:id=5790965ee892b099963b9937a45f4510")
        == "1dd7def42a90e33a71b58037273400c73799b379bdeaa298aada4192962103a0"
    )


def test_philips_user_id_from_jwt() -> None:
    payload = base64.urlsafe_b64encode(json.dumps({"sub": "abc-123"}).encode()).rstrip(b"=")
    token = f"x.{payload.decode()}.y"
    assert jwt_claims(token)["sub"] == "abc-123"
    assert philips_user_id("abc-123") == "PHILIPS:abc-123"
    assert philips_user_id("PHILIPS:abc-123") == "PHILIPS:abc-123"
    assert jwt_claims("not-a-jwt") == {}


def test_cloud_device_from_mxchip_sample() -> None:
    # Shape documented from the app's /enduser/deviceList/ response
    dev = CloudDevice.from_mxchip(
        {
            "device_id": "0123456789abcdef0123456789abcdef",
            "device_info": {"name": "Bedroom", "modelid": "CX5120/11", "type": "Apollo"},
        }
    )
    assert dev.uuid == "0123456789abcdef0123456789abcdef"
    assert dev.name == "Bedroom"
    assert dev.model == "CX5120/11"
    assert dev.backend == "mxchip"


def test_shadow_reported() -> None:
    msg = {"state": {"reported": {"D03102": 1}, "desired": {"D03102": 0}}}
    assert shadow_reported("$aws/things/x/shadow/get/accepted", msg) == {"D03102": 1}
    assert shadow_reported("$aws/things/x/shadow/update/accepted", msg) == {"D03102": 1}
    docs = {"current": {"state": {"reported": {"D03224": 201}}}}
    assert shadow_reported("$aws/things/x/shadow/update/documents", docs) == {"D03224": 201}
    # delta holds desired changes, not device state
    assert shadow_reported("$aws/things/x/shadow/update/delta", {"state": {"D03102": 1}}) == {}


def test_ncp_properties_prefixes_other_ports() -> None:
    msg = {
        "data": [
            {"portName": "Status", "properties": {"D03102": 1}},
            {"portName": "filtRd", "properties": {"D0540E": 10}},
        ]
    }
    assert ncp_properties(msg) == {"D03102": 1, "filtRd.D0540E": 10}


def test_values_as_strings_and_fan_variant() -> None:
    data = {"D03102": "1", "D0310A": "3", "D0310C": "65", "D03224": "212", "D0313F": "67"}
    assert CX5120.is_on(data)
    assert CX5120.preset_for(data) == "high"
    assert CX5120.room_temperature(data) == 21.2
    assert CX5120.level_for(data) == "medium"
    assert CX5120.preset_for({"D03102": 1, "D0310A": 1, "D0310C": 127}) == "ventilation"


async def test_shadow_link_messages_and_commands() -> None:
    received: list[dict] = []
    link = ShadowLink(asyncio.get_running_loop(), "dev1", received.append, lambda c: None)
    published: list[tuple[str, str]] = []
    link._publish = lambda topic, payload: published.append((topic, payload)) or True  # type: ignore[method-assign]

    assert link.set_properties({"D03102": 1})
    topic, payload = published[-1]
    assert topic == "$aws/things/dev1/shadow/update"
    body = json.loads(payload)
    assert body["state"] == {"desired": {"D03102": 1}}
    assert body["clientToken"]

    link.request_status()
    assert published[-1] == ("$aws/things/dev1/shadow/get", "{}")

    client = object()
    link._client = client  # type: ignore[assignment]
    msg = SimpleNamespace(
        topic="$aws/things/dev1/shadow/get/accepted",
        payload=json.dumps({"state": {"reported": {"D03102": 1, "D03224": 205}}}).encode(),
    )
    link._on_message(client, None, msg)  # type: ignore[arg-type]
    await asyncio.sleep(0)
    assert received == [{"D03102": 1, "D03224": 205}]
    assert "$aws/things/dev1/shadow/update/accepted" in link._subscriptions()
