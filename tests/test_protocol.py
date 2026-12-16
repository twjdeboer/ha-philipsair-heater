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
