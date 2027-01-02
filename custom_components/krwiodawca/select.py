"""Formularz nowej donacji: rodzaj."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import KINDS
from .entity import DonorEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    donor = entry.runtime_data
    async_add_entities([FormKind(donor, "select", "form_type"), DriveChoice(donor, "select", "drive")])


class FormKind(DonorEntity, SelectEntity):
    """Rodzaj nowej donacji."""

    _attr_options = KINDS

    @property
    def current_option(self) -> str:
        return self.donor.form["kind"]

    async def async_select_option(self, option: str) -> None:
        self.donor.form["kind"] = option
        self.donor.refresh()


class DriveChoice(DonorEntity, SelectEntity):
    """Akcja w pobliżu, którą można zaplanować jednym przyciskiem."""

    _unrecorded_attributes = frozenset({"options"})

    @property
    def options(self) -> list[str]:
        return list(self.donor.drive_choices())

    @property
    def current_option(self) -> str | None:
        chosen = self.donor.form.get("drive")
        return chosen if chosen in self.donor.drive_choices() else None

    async def async_select_option(self, option: str) -> None:
        self.donor.form["drive"] = option
        self.async_write_ha_state()
