"""Base entity."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    CONF_DEVICE_MODEL,
    CONF_DEVICE_NAME,
    DOMAIN,
    KEY_CTN,
    KEY_MODEL_ID,
    KEY_SW_VERSION,
)
from .coordinator import PhilipsHeaterCoordinator
from .models import HeaterModel


class PhilipsHeaterEntity(CoordinatorEntity[PhilipsHeaterCoordinator]):
    """Common entity behaviour."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: PhilipsHeaterCoordinator, key: str) -> None:
        """Initialize."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{coordinator.device_uuid}_{key}"
        data = coordinator.data or {}
        model = (
            data.get(KEY_CTN)
            or data.get(KEY_MODEL_ID)
            or entry.data.get(CONF_DEVICE_MODEL)
            or coordinator.model.name
        )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.device_uuid)},
            name=entry.data[CONF_DEVICE_NAME],
            manufacturer="Philips",
            model=str(model),
            sw_version=str(data[KEY_SW_VERSION]) if data.get(KEY_SW_VERSION) else None,
        )

    @property
    def available(self) -> bool:
        """Available while the device is reachable through the cloud."""
        return self.coordinator.device_available

    @property
    def _model(self) -> HeaterModel:
        return self.coordinator.model

    @property
    def _data(self) -> dict:
        return self.coordinator.data or {}
