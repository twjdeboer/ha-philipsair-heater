"""Climate entity: the heater as a thermostat."""

from __future__ import annotations

from typing import Any

from homeassistant.components.climate import (
    SWING_OFF,
    SWING_ON,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import PhilipsHeaterConfigEntry, PhilipsHeaterCoordinator
from .entity import PhilipsHeaterEntity
from .models import LEVEL_FAN, LEVEL_IDLE, LEVEL_OFF, same_value


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PhilipsHeaterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the climate entity."""
    async_add_entities([PhilipsHeaterClimate(entry.runtime_data)])


class PhilipsHeaterClimate(PhilipsHeaterEntity, ClimateEntity):
    """The heater as a thermostat."""

    _attr_name = None
    _attr_translation_key = "heater"
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = 1

    def __init__(self, coordinator: PhilipsHeaterCoordinator) -> None:
        """Initialize."""
        super().__init__(coordinator, "climate")
        model = self._model
        self._attr_min_temp = model.min_temp
        self._attr_max_temp = model.max_temp
        self._attr_preset_modes = list(model.presets)
        modes = [HVACMode.OFF, HVACMode.HEAT]
        if model.auto_preset:
            modes.append(HVACMode.AUTO)
        if model.fan_preset:
            modes.append(HVACMode.FAN_ONLY)
        self._attr_hvac_modes = modes
        features = (
            ClimateEntityFeature.TARGET_TEMPERATURE
            | ClimateEntityFeature.PRESET_MODE
            | ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
        )
        if model.oscillation:
            features |= ClimateEntityFeature.SWING_MODE
            self._attr_swing_modes = [SWING_ON, SWING_OFF]
        self._attr_supported_features = features

    @property
    def current_temperature(self) -> float | None:
        """Room temperature."""
        return self._model.room_temperature(self._data)

    @property
    def target_temperature(self) -> float | None:
        """Target temperature."""
        value = self._data.get(self._model.target_temp)
        try:
            return float(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    @property
    def preset_mode(self) -> str | None:
        """Current preset."""
        return self._model.preset_for(self._data)

    @property
    def hvac_mode(self) -> HVACMode | None:
        """Current HVAC mode."""
        model = self._model
        if not model.is_on(self._data):
            return HVACMode.OFF
        preset = self.preset_mode
        if preset is not None and preset == model.auto_preset:
            return HVACMode.AUTO
        if preset is not None and preset == model.fan_preset:
            return HVACMode.FAN_ONLY
        return HVACMode.HEAT

    @property
    def hvac_action(self) -> HVACAction | None:
        """What the heater is doing right now."""
        level = self._model.level_for(self._data)
        if level == LEVEL_OFF:
            return HVACAction.OFF
        if level == LEVEL_IDLE:
            return HVACAction.IDLE
        if level == LEVEL_FAN:
            return HVACAction.FAN
        if level is not None:
            return HVACAction.HEATING
        return None

    @property
    def swing_mode(self) -> str | None:
        """Oscillation."""
        model = self._model
        value = self._data.get(model.oscillation) if model.oscillation else None
        if value is None:
            return None
        return SWING_OFF if same_value(value, model.oscillation_off) else SWING_ON

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Heating level as reported by the device."""
        return {"heating_level": self._model.level_for(self._data)}

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set HVAC mode."""
        model = self._model
        if hvac_mode == HVACMode.OFF:
            await self.async_turn_off()
        elif hvac_mode == HVACMode.AUTO and model.auto_preset:
            await self.async_set_preset_mode(model.auto_preset)
        elif hvac_mode == HVACMode.FAN_ONLY and model.fan_preset:
            await self.async_set_preset_mode(model.fan_preset)
        elif hvac_mode == HVACMode.HEAT:
            preset = self.preset_mode
            if self.hvac_mode != HVACMode.HEAT or preset not in model.heating_presets:
                # prefer a fixed heating level over the auto preset for "heat"
                manual = [p for p in model.heating_presets if p != model.auto_preset]
                preset = manual[-1] if manual else model.default_heating_preset
            await self.async_set_preset_mode(preset)

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Set preset (turns the heater on)."""
        model = self._model
        await self.coordinator.async_send(
            {model.power: model.power_on, **model.presets[preset_mode]}
        )

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set target temperature."""
        temperature = kwargs.get(ATTR_TEMPERATURE)
        if temperature is None:
            return
        model = self._model
        target = max(model.min_temp, min(model.max_temp, round(float(temperature))))
        await self.coordinator.async_send({model.target_temp: target})

    async def async_set_swing_mode(self, swing_mode: str) -> None:
        """Set oscillation."""
        model = self._model
        if not model.oscillation:
            return
        value = model.oscillation_on if swing_mode == SWING_ON else model.oscillation_off
        await self.coordinator.async_send({model.oscillation: value})

    async def async_turn_on(self) -> None:
        """Turn on (the device keeps its last mode)."""
        await self.coordinator.async_send({self._model.power: self._model.power_on})

    async def async_turn_off(self) -> None:
        """Turn off."""
        await self.coordinator.async_send({self._model.power: self._model.power_off})
