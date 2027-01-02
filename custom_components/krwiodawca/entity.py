"""Wspólne klasy encji."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import slugify

from .const import DOMAIN, VERSION
from .coordinator import RegionCoordinator
from .donor import DonorData


def _device(entry: ConfigEntry, model: str) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title,
        manufacturer="Krwiodawca",
        model=model,
        sw_version=VERSION,
        entry_type=DeviceEntryType.SERVICE,
    )


class RegionEntity(CoordinatorEntity[RegionCoordinator]):
    """Encja okolicy."""

    _attr_has_entity_name = True
    _attr_attribution = "Dane: krwiodawcy.org, RCKiK Lublin, GeoNames, © autorzy OpenStreetMap"

    def __init__(self, coordinator: RegionCoordinator, platform: str, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = _device(entry, "Zapasy krwi i akcje poboru")
        self.entity_id = f"{platform}.krwiodawca_{slugify(key)}"

    @property
    def available(self) -> bool:
        """Akcje i stacja mają własne źródła, więc awaria strony z zapasami ich nie wyłącza."""
        return self.coordinator.data is not None


class DonorEntity(Entity):
    """Encja dawcy."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, donor: DonorData, platform: str, key: str) -> None:
        self.donor = donor
        self._attr_unique_id = f"{donor.entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = _device(donor.entry, "Dawca krwi")
        self.entity_id = f"{platform}.krwiodawca_{slugify(donor.entry.title)}_{key}"

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.donor.listen(self.async_write_ha_state))
