"""Alert o braku krwi."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import RegionEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([ShortageAlert(entry.runtime_data, "binary_sensor", "shortage")])


class ShortageAlert(RegionEntity, BinarySensorEntity):
    """Włączony, gdy w którymś z obserwowanych centrów brakuje krwi."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.data.shortages)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"braki": [f"{s['centrum']} {s['grupa']}: {s['poziom']}" for s in self.coordinator.data.shortages]}
