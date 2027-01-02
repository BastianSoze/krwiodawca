"""Krwiodawca: zapasy krwi, akcje poboru i historia donacji w Polsce."""

from __future__ import annotations

from pathlib import Path

import voluptuous as vol
from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from . import export
from .const import (
    BACKUP_DIR,
    COMBO,
    CONF_EVENTS,
    CONF_KIND,
    DOMAIN,
    KIND_DONOR,
    KIND_MAIL,
    KIND_REGION,
    KINDS,
    PLATELETS,
    WHOLE,
)
from .coordinator import RegionCoordinator
from .donor import DonorData
from .http import ExportView, async_register_card
from .rules import Donation

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
REGION_PLATFORMS = [Platform.BINARY_SENSOR, Platform.CALENDAR, Platform.SENSOR, Platform.SWITCH]
DONOR_PLATFORMS = [
    Platform.BUTTON,
    Platform.CALENDAR,
    Platform.DATE,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]

ADD = vol.Schema(
    {
        vol.Required("config_entry_id"): cv.string,
        vol.Required("date"): cv.date,
        vol.Required("type", default=WHOLE): vol.In(KINDS),
        vol.Optional("amount"): vol.All(vol.Coerce(int), vol.Range(1, 1000)),
        vol.Optional("plasma_amount"): vol.All(vol.Coerce(int), vol.Range(0, 1000)),
        vol.Optional("doses", default=1): vol.All(vol.Coerce(float), vol.Range(0, 3)),
        vol.Optional("place", default=""): cv.string,
    }
)
REMOVE = vol.Schema({vol.Required("config_entry_id"): cv.string, vol.Required("donation_id"): cv.string})


def _donor(hass: HomeAssistant, call: ServiceCall) -> DonorData:
    entry = hass.config_entries.async_get_entry(call.data["config_entry_id"])
    if entry is None or entry.domain != DOMAIN or entry.data[CONF_KIND] != KIND_DONOR:
        raise ServiceValidationError("To nie jest wpis dawcy krwi")
    if entry.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError("Wpis dawcy nie jest wczytany")
    return entry.runtime_data


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async def add(call: ServiceCall) -> None:
        kind = call.data["type"]
        donor = _donor(hass, call)
        await donor.async_put(
            Donation(
                call.data["date"],
                kind,
                call.data.get("amount", int(donor.amounts[PLATELETS if kind == COMBO else kind])),
                call.data["doses"],
                call.data["place"],
                plasma_ml=call.data.get("plasma_amount", int(donor.amounts["extra_plasma"])) if kind == COMBO else 0,
            )
        )

    async def remove(call: ServiceCall) -> None:
        if not await _donor(hass, call).async_remove(call.data["donation_id"]):
            raise ServiceValidationError("Nie ma donacji o takim identyfikatorze")

    hass.http.register_view(ExportView())
    await async_register_card(hass)
    hass.services.async_register(DOMAIN, "add_donation", add, ADD)
    hass.services.async_register(DOMAIN, "remove_donation", remove, REMOVE)
    return True


def _platforms(entry: ConfigEntry) -> list[Platform]:
    return REGION_PLATFORMS if entry.data[CONF_KIND] == KIND_REGION else DONOR_PLATFORMS


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if entry.data[CONF_KIND] == KIND_MAIL:
        return True  # samo konto; korzystają z niego pozostałe wpisy
    if entry.data[CONF_KIND] == KIND_REGION:
        coordinator = RegionCoordinator(hass, entry)
        await coordinator.async_config_entry_first_refresh()
        entry.runtime_data = coordinator
        entry.async_on_unload(coordinator.notifier.daily(coordinator.async_daily))
    else:
        donor = DonorData(hass, entry)
        await donor.async_load()
        entry.runtime_data = donor
        entry.async_on_unload(donor.async_start())
    await hass.config_entries.async_forward_entry_setups(entry, _platforms(entry))
    if entry.data[CONF_KIND] == KIND_DONOR:
        await entry.runtime_data.async_check_level()
    before = _without_events(entry)

    async def updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
        if _without_events(entry) != before:  # sam przełącznik powiadomienia nie wymaga wczytania od nowa
            await hass.config_entries.async_reload(entry.entry_id)
        elif isinstance(entry.runtime_data, DonorData):
            entry.runtime_data.refresh()
        else:
            entry.runtime_data.async_update_listeners()

    entry.async_on_unload(entry.add_update_listener(updated))
    return True


def _without_events(entry: ConfigEntry) -> dict:
    return {k: v for k, v in entry.options.items() if k != CONF_EVENTS}


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if entry.data[CONF_KIND] == KIND_MAIL:
        return True
    if not await hass.config_entries.async_unload_platforms(entry, _platforms(entry)):
        return False
    await entry.runtime_data.async_flush()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    store: Store[dict] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
    if entry.data[CONF_KIND] == KIND_DONOR and (saved := await store.async_load()) and saved["donations"]:
        donations = [Donation.from_dict(d) for d in saved["donations"]]
        now = dt_util.now()
        target = Path(hass.config.path(BACKUP_DIR, f"{slugify(entry.title)}-{now:%Y-%m-%d-%H%M%S}.csv"))

        def backup() -> None:
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(export.to_csv(donations, now.date()))

        await hass.async_add_executor_job(backup)  # bez udanej kopii historia zostaje na dysku
        persistent_notification.async_create(
            hass,
            f"Historia ({len(donations)}) jest bezpieczna w pliku {BACKUP_DIR}/{target.name}. "
            f"Żeby ją odzyskać, dodaj dawcę „{entry.title}” jeszcze raz i wybierz przywrócenie.",
            f"Usunięto dawcę: {entry.title}",
            f"{DOMAIN}_removed_{slugify(entry.title)}",
        )
    await store.async_remove()
