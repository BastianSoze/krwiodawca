"""Zapis donacji i potwierdzenie planu."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import DonorEntity
from .http import async_email_report, offer


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    donor = entry.runtime_data
    async_add_entities(
        [
            SaveButton(donor, "button", "save"),
            ConfirmButton(donor, "button", "confirm"),
            PlanButton(donor, "button", "plan"),
            CancelButton(donor, "button", "cancel_plan"),
            ExportButton(donor, "button", "export"),
            EmailButton(donor, "button", "email_report"),
        ]
    )


class SaveButton(DonorEntity, ButtonEntity):
    """Zapisuje donację z formularza; data w przyszłości tworzy plan."""

    async def async_press(self) -> None:
        form = self.donor.form
        if any(d.day == form["day"] and d.kind == form["kind"] and not d.planned for d in self.donor.donations):
            raise ServiceValidationError("Taka donacja z tego dnia jest już zapisana")
        await self.donor.async_put(self.donor.from_form())


class ConfirmButton(DonorEntity, ButtonEntity):
    """Zaplanowana donacja się odbyła."""

    @property
    def available(self) -> bool:
        return self.donor.planned is not None

    async def async_press(self) -> None:
        if not await self.donor.async_confirm():
            raise ServiceValidationError("Nie ma zaplanowanej donacji, której termin już nadszedł")


class PlanButton(DonorEntity, ButtonEntity):
    """Planuje donację na wybranej akcji albo w dniu z formularza."""

    async def async_press(self) -> None:
        await self.donor.async_plan()


class CancelButton(DonorEntity, ButtonEntity):
    """Rezygnacja z zaplanowanej donacji."""

    @property
    def available(self) -> bool:
        return self.donor.planned is not None

    async def async_press(self) -> None:
        if plan := self.donor.planned:
            await self.donor.async_remove(plan.id)


class ExportButton(DonorEntity, ButtonEntity):
    """Raport PDF i plik CSV: linki przychodzą w powiadomieniu."""

    async def async_press(self) -> None:
        offer(self.hass, self.donor)


class EmailButton(DonorEntity, ButtonEntity):
    """Raport PDF i plik CSV na adresy e-mail z ustawień."""

    async def async_press(self) -> None:
        await async_email_report(self.hass, self.donor)
