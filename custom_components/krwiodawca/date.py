"""Formularz nowej donacji: data."""

from __future__ import annotations

from datetime import date

from homeassistant.components.date import DateEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import DonorEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([FormDate(entry.runtime_data, "date", "form_date")])


class FormDate(DonorEntity, DateEntity):
    """Data nowej donacji."""

    @property
    def native_value(self) -> date:
        return self.donor.form["day"]

    async def async_set_value(self, value: date) -> None:
        self.donor.form["day"] = value
        self.async_write_ha_state()
