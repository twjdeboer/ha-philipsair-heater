"""Sensors: room temperature, heating level, error code."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import PhilipsHeaterConfigEntry, PhilipsHeaterCoordinator
from .entity import PhilipsHeaterEntity
from .models import HEATING_LEVELS, HeaterModel


@dataclass(frozen=True, kw_only=True)
class PhilipsSensorDescription(SensorEntityDescription):
    """Sensor description with model-aware value and support functions."""

    value_fn: Callable[[HeaterModel, dict[str, Any]], Any]
    supported_fn: Callable[[HeaterModel], bool] = lambda _model: True


SENSORS: tuple[PhilipsSensorDescription, ...] = (
    PhilipsSensorDescription(
        key="temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        value_fn=lambda model, data: model.room_temperature(data),
    ),
    PhilipsSensorDescription(
        key="heating_level",
        translation_key="heating_level",
        device_class=SensorDeviceClass.ENUM,
        options=HEATING_LEVELS,
        value_fn=lambda model, data: model.level_for(data),
        supported_fn=lambda model: model.heating_level is not None,
    ),
    PhilipsSensorDescription(
        key="error_code",
        translation_key="error_code",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda model, data: data.get(model.error_code) if model.error_code else None,
        supported_fn=lambda model: model.error_code is not None,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PhilipsHeaterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up sensors."""
    coordinator = entry.runtime_data
    async_add_entities(
        PhilipsSensor(coordinator, d) for d in SENSORS if d.supported_fn(coordinator.model)
    )


class PhilipsSensor(PhilipsHeaterEntity, SensorEntity):
    """A sensor."""

    entity_description: PhilipsSensorDescription

    def __init__(
        self, coordinator: PhilipsHeaterCoordinator, description: PhilipsSensorDescription
    ) -> None:
        """Initialize."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        """Value."""
        return self.entity_description.value_fn(self._model, self._data)
