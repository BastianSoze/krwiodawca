"""Formularz nowej donacji: ilości."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import TYPES
from .donor import DonorData
from .entity import DonorEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    donor: DonorData = entry.runtime_data
    async_add_entities([*(FormAmount(donor, kind) for kind in [*TYPES, "extra_plasma"]), FormDoses(donor)])


class _Form(DonorEntity, NumberEntity):
    """Pole formularza zapamiętujące wartość."""

    _attr_mode = NumberMode.BOX
    _key: str

    @property
    def native_value(self) -> float:
        return self.donor.amounts[self._key]

    async def async_set_native_value(self, value: float) -> None:
        self.donor.set_amount(self._key, value)
        self.async_write_ha_state()


class FormAmount(_Form):
    """Ilość krwi, osocza albo płytek w ml."""

    _attr_native_min_value = 1
    _attr_native_max_value = 1000
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfVolume.MILLILITERS

    def __init__(self, donor: DonorData, kind: str) -> None:
        super().__init__(donor, "number", f"amount_{kind}")
        self._key = kind


class FormDoses(_Form):
    """Dawki terapeutyczne płytek; zależy od nich przelicznik do odznaki."""

    _attr_native_min_value = 0.1
    _attr_native_max_value = 3
    _attr_native_step = 0.1
    _key = "doses"

    def __init__(self, donor: DonorData) -> None:
        super().__init__(donor, "number", "platelet_doses")
