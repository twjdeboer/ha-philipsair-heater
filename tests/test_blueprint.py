"""The optional blueprint drives the Heating switch from a humidity sensor."""

from __future__ import annotations

from pathlib import Path
import shutil

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from .conftest import status_message
from .test_init import HEATING, OFF_STATUS, _setup

BLUEPRINT = (
    Path(__file__).parent.parent
    / "blueprints/automation/philips_air_heater/humidity_heating.yaml"
)


async def _setup_blueprint(hass: HomeAssistant, config_entry, fake_link, **extra):
    link = await _setup(hass, config_entry, fake_link)
    link.on_properties(status_message(**OFF_STATUS))
    await hass.async_block_till_done()

    dest = Path(hass.config.path("blueprints/automation/philips_air_heater/humidity_heating.yaml"))
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(BLUEPRINT, dest)

    hass.states.async_set("sensor.hum", "60", {"device_class": "humidity"})
    hass.states.async_set("sensor.temp", "19", {"device_class": "temperature"})
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "use_blueprint": {
                    "path": "philips_air_heater/humidity_heating.yaml",
                    "input": {
                        "humidity_sensor": "sensor.hum",
                        "heater": HEATING,
                        "target_humidity": 65,
                        "hysteresis": 2,
                        "temperature_sensor": "sensor.temp",
                        "max_temperature": 22,
                        **extra,
                    },
                }
            }
        },
    )
    await hass.async_block_till_done()
    shutil.rmtree(dest.parent, ignore_errors=True)
    return link


async def test_blueprint(hass: HomeAssistant, config_entry, fake_link, mock_cloud_api) -> None:
    link = await _setup_blueprint(hass, config_entry, fake_link)
    sent = len(link.sent)

    hass.states.async_set("sensor.hum", "70", {"device_class": "humidity"})
    await hass.async_block_till_done()
    assert link.sent[sent:] == [{"D03102": 1, "D0310A": 3, "D0310C": 0}]

    # Too warm: switch off even though it is still humid
    hass.states.async_set("sensor.temp", "23", {"device_class": "temperature"})
    hass.states.async_set("sensor.hum", "71", {"device_class": "humidity"})
    await hass.async_block_till_done()
    assert link.sent[-1] == {"D03102": 0}


async def test_blueprint_quiet_hours(
    hass: HomeAssistant, config_entry, fake_link, mock_cloud_api
) -> None:
    link = await _setup_blueprint(
        hass, config_entry, fake_link, quiet_start="00:00:00", quiet_end="23:59:59"
    )
    sent = len(link.sent)
    hass.states.async_set("sensor.hum", "75", {"device_class": "humidity"})
    await hass.async_block_till_done()
    assert link.sent[sent:] == []
