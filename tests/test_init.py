"""Setup, entities, commands and humidity control through Generic Hygrostat."""

from __future__ import annotations

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    ATTR_PRESET_MODE,
    SERVICE_SET_HVAC_MODE,
    SERVICE_SET_PRESET_MODE,
    SERVICE_SET_TEMPERATURE,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID, ATTR_TEMPERATURE, STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from .conftest import status_message

CLIMATE = "climate.living_room_heater"
HEATING = "switch.living_room_heater_heating"
TEMP = "sensor.living_room_heater_temperature"
LEVEL = "sensor.living_room_heater_heating_level"

OFF_STATUS = dict(D03102=0, D0310A=3, D0310C=0, D0310E=21, D03224=198, D0313F=-16, D03130=100)


async def _setup(hass: HomeAssistant, entry, fake_link):
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    link = fake_link.instances[-1]
    return link


async def test_setup_and_state(hass: HomeAssistant, config_entry, fake_link, mock_cloud_api) -> None:
    link = await _setup(hass, config_entry, fake_link)
    assert config_entry.state is ConfigEntryState.LOADED
    assert link.device_mqtt_id == f"da-{config_entry.unique_id}"
    assert link.client_id.endswith("_ha")
    assert link.status_requests >= 1

    # Nothing heard yet -> unavailable
    assert hass.states.get(CLIMATE).state == "unavailable"

    link.on_properties(status_message(**OFF_STATUS))
    await hass.async_block_till_done()
    state = hass.states.get(CLIMATE)
    assert state.state == HVACMode.OFF
    assert state.attributes["current_temperature"] == 19.8
    assert state.attributes["temperature"] == 21
    assert hass.states.get(HEATING).state == STATE_OFF
    assert hass.states.get(TEMP).state == "19.8"
    assert hass.states.get(LEVEL).state == "off"
    assert hass.states.get("switch.living_room_heater_beep").state == STATE_ON
    # child lock not reported by this device -> unavailable
    assert hass.states.get("switch.living_room_heater_child_lock").state == "unavailable"

    link.on_properties(status_message(D03102=1, D0310C=65, D0313F=65))
    await hass.async_block_till_done()
    state = hass.states.get(CLIMATE)
    assert state.state == HVACMode.HEAT
    assert state.attributes[ATTR_PRESET_MODE] == "high"
    assert state.attributes["hvac_action"] == "heating"
    assert hass.states.get(HEATING).state == STATE_ON
    assert hass.states.get(LEVEL).state == "strong"

    assert await hass.config_entries.async_unload(config_entry.entry_id)
    assert not link.connected


async def test_climate_commands(hass: HomeAssistant, config_entry, fake_link, mock_cloud_api) -> None:
    link = await _setup(hass, config_entry, fake_link)
    link.on_properties(status_message(**OFF_STATUS))
    await hass.async_block_till_done()

    await hass.services.async_call(
        "climate", SERVICE_SET_HVAC_MODE, {ATTR_ENTITY_ID: CLIMATE, ATTR_HVAC_MODE: "auto"}, blocking=True
    )
    assert link.sent[-1] == {"D03102": 1, "D0310A": 3, "D0310C": 0}
    assert hass.states.get(CLIMATE).state == HVACMode.AUTO  # optimistic

    await hass.services.async_call(
        "climate", SERVICE_SET_PRESET_MODE, {ATTR_ENTITY_ID: CLIMATE, ATTR_PRESET_MODE: "ventilation"}, blocking=True
    )
    assert link.sent[-1] == {"D03102": 1, "D0310A": 1, "D0310C": -127}

    await hass.services.async_call(
        "climate", SERVICE_SET_TEMPERATURE, {ATTR_ENTITY_ID: CLIMATE, ATTR_TEMPERATURE: 19.6}, blocking=True
    )
    assert link.sent[-1] == {"D0310E": 20}

    await hass.services.async_call(
        "climate", SERVICE_SET_HVAC_MODE, {ATTR_ENTITY_ID: CLIMATE, ATTR_HVAC_MODE: "heat"}, blocking=True
    )
    assert link.sent[-1] == {"D03102": 1, "D0310A": 3, "D0310C": 66}

    await hass.services.async_call("climate", "turn_off", {ATTR_ENTITY_ID: CLIMATE}, blocking=True)
    assert link.sent[-1] == {"D03102": 0}


async def test_heating_switch_uses_option(hass: HomeAssistant, config_entry, fake_link, mock_cloud_api) -> None:
    link = await _setup(hass, config_entry, fake_link)
    link.on_properties(status_message(**OFF_STATUS))
    await hass.async_block_till_done()

    await hass.services.async_call("switch", "turn_on", {ATTR_ENTITY_ID: HEATING}, blocking=True)
    assert link.sent[-1] == {"D03102": 1, "D0310A": 3, "D0310C": 0}

    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"heating_preset": "low"}
    )
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()

    await hass.services.async_call("switch", "turn_on", {ATTR_ENTITY_ID: HEATING}, blocking=True)
    assert link.sent[-1] == {"D03102": 1, "D0310A": 3, "D0310C": 66}

    await hass.services.async_call("switch", "turn_off", {ATTR_ENTITY_ID: HEATING}, blocking=True)
    assert link.sent[-1] == {"D03102": 0}


async def test_generic_hygrostat_drives_heater(
    hass: HomeAssistant, config_entry, fake_link, mock_cloud_api
) -> None:
    """The humidity logic lives in HA's Generic Hygrostat, not in this integration."""
    link = await _setup(hass, config_entry, fake_link)
    link.on_properties(status_message(**OFF_STATUS))
    await hass.async_block_till_done()

    hass.states.async_set("sensor.bathroom_humidity", "60", {"unit_of_measurement": "%"})
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(
        hass,
        "generic_hygrostat",
        {
            "generic_hygrostat": {
                "name": "Humidity control",
                "humidifier": HEATING,
                "target_sensor": "sensor.bathroom_humidity",
                "device_class": "dehumidifier",
                "target_humidity": 65,
                "dry_tolerance": 2,
                "wet_tolerance": 2,
                "initial_state": True,
            }
        },
    )
    await hass.async_block_till_done()
    sent_before = len(link.sent)

    hass.states.async_set("sensor.bathroom_humidity", "70", {"unit_of_measurement": "%"})
    await hass.async_block_till_done()
    assert link.sent[sent_before:] == [{"D03102": 1, "D0310A": 3, "D0310C": 0}]
    assert hass.states.get(HEATING).state == STATE_ON

    hass.states.async_set("sensor.bathroom_humidity", "62", {"unit_of_measurement": "%"})
    await hass.async_block_till_done()
    assert link.sent[-1] == {"D03102": 0}
    assert hass.states.get(HEATING).state == STATE_OFF


async def test_reconnect_after_disconnect(
    hass: HomeAssistant, config_entry, fake_link, mock_cloud_api
) -> None:
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    link = await _setup(hass, config_entry, fake_link)
    link.on_properties(status_message(**OFF_STATUS))
    link.connected = False
    link.on_connection(False)
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).state == "unavailable"

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=10))
    await hass.async_block_till_done()
    assert link.connected


async def test_mxchip_backend(
    hass: HomeAssistant, mxchip_entry, fake_link, mock_cloud_api, mock_mxchip_api, freezer
) -> None:
    from datetime import timedelta

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    config_entry = mxchip_entry
    link = await _setup(hass, config_entry, fake_link)
    assert config_entry.state is ConfigEntryState.LOADED
    # MxChip things are addressed by the bare device id
    assert link.device_mqtt_id == config_entry.unique_id
    assert link.connect_args[0]["host"].startswith("wss://")
    mock_cloud_api.assert_not_called()  # no Versuni signature needed

    link.on_properties({"D03102": 1, "D0310A": "3", "D0310C": 66, "D03224": 190, "connected": True})
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).state == HVACMode.HEAT
    assert hass.states.get(CLIMATE).attributes[ATTR_PRESET_MODE] == "low"

    await hass.services.async_call("switch", "turn_off", {ATTR_ENTITY_ID: HEATING}, blocking=True)
    assert link.sent[-1] == {"D03102": 0}

    # Device reported as disconnected from the cloud -> unavailable
    link.on_properties({"connected": False})
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).state == "unavailable"

    # Pre-signed URL renewed before it expires
    calls = mock_mxchip_api.call_count
    for _ in range(11):
        freezer.tick(timedelta(minutes=5))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
    assert mock_mxchip_api.call_count > calls
