"""Switches: heating on/off (for automations and hygrostats), plus device toggles."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_HEATING_PRESET
from .coordinator import PhilipsHeaterConfigEntry, PhilipsHeaterCoordinator
from .entity import PhilipsHeaterEntity
from .models import ToggleProperty


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PhilipsHeaterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up switches."""
    coordinator = entry.runtime_data
    entities: list[SwitchEntity] = [PhilipsHeatingSwitch(coordinator)]
    entities.extend(PhilipsToggleSwitch(coordinator, t) for t in coordinator.model.toggles)
    async_add_entities(entities)


class PhilipsHeatingSwitch(PhilipsHeaterEntity, SwitchEntity):
    """On = powered on in a heating preset; off = powered off.

    This is the entity to give to a Generic Hygrostat, or to any automation
    that should simply start and stop heating. It holds no control logic.
    """

    _attr_translation_key = "heating"

    def __init__(self, coordinator: PhilipsHeaterCoordinator) -> None:
        """Initialize."""
        super().__init__(coordinator, "heating")

    @property
    def is_on(self) -> bool | None:
        """True while heating is enabled."""
        model = self._model
        if model.power not in self._data:
            return None
        return (
            self._data[model.power] == model.power_on
            and model.preset_for(self._data) in model.heating_presets
        )

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn heating on in the preset chosen in the integration options."""
        model = self._model
        preset = self.coordinator.config_entry.options.get(
            CONF_HEATING_PRESET, model.default_heating_preset
        )
        if preset not in model.heating_presets:
            preset = model.default_heating_preset
        await self.coordinator.async_send({model.power: model.power_on, **model.presets[preset]})

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the heater off."""
        await self.coordinator.async_send({self._model.power: self._model.power_off})


class PhilipsToggleSwitch(PhilipsHeaterEntity, SwitchEntity):
    """A switch backed by one device property."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: PhilipsHeaterCoordinator, toggle: ToggleProperty) -> None:
        """Initialize."""
        super().__init__(coordinator, toggle.key)
        self._attr_translation_key = toggle.key
        self._toggle = toggle

    @property
    def available(self) -> bool:
        """Only available if the device reports this property."""
        return super().available and self._toggle.prop in self._data

    @property
    def is_on(self) -> bool | None:
        """State."""
        value = self._data.get(self._toggle.prop)
        if value is None:
            return None
        return value != self._toggle.off

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on."""
        await self.coordinator.async_send({self._toggle.prop: self._toggle.on})

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off."""
        await self.coordinator.async_send({self._toggle.prop: self._toggle.off})
