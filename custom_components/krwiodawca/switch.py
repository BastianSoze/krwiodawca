"""Przełączniki: które powiadomienia wysyłać."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_KIND, DONOR_EVENTS, KIND_REGION, REGION_EVENTS
from .entity import DonorEntity, RegionEntity
from .notifier import Notifier


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    if entry.data[CONF_KIND] == KIND_REGION:
        async_add_entities(RegionSwitch(entry.runtime_data, "switch", e) for e in REGION_EVENTS)
    else:
        donor = entry.runtime_data
        async_add_entities(DonorSwitch(donor, "switch", e) for e in DONOR_EVENTS)
        if donor.period_enabled:
            async_add_entities([PeriodSwitch(donor, "switch", "period_now")])


class _EventSwitch(SwitchEntity):
    _attr_entity_category = EntityCategory.CONFIG

    @property
    def _notifier(self) -> Notifier:
        raise NotImplementedError

    @property
    def is_on(self) -> bool:
        return self._notifier.wants(self.translation_key)

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._notifier.toggle(self.translation_key, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._notifier.toggle(self.translation_key, False)


class RegionSwitch(RegionEntity, _EventSwitch):
    """Powiadomienie o okolicy."""

    @property
    def available(self) -> bool:
        return True

    @property
    def _notifier(self) -> Notifier:
        return self.coordinator.notifier


class DonorSwitch(DonorEntity, _EventSwitch):
    """Powiadomienie dawcy."""

    @property
    def _notifier(self) -> Notifier:
        return self.donor.notifier


class PeriodSwitch(DonorEntity, SwitchEntity):
    """„Mam teraz okres”. Działa sam; czujnik cyklu z innego dodatku jest tylko ułatwieniem."""

    @property
    def is_on(self) -> bool:
        return self.donor.period["on"]

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.donor.set_period(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.donor.set_period(False)
