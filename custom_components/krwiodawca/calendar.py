"""Kalendarze: akcje w okolicy oraz donacje dawcy."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import rules
from .const import CONF_KIND, CONF_LEAVE, KIND_REGION, TYPE_PL
from .entity import DonorEntity, RegionEntity

DAY = timedelta(days=1)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    if entry.data[CONF_KIND] == KIND_REGION:
        async_add_entities([DriveCalendar(entry.runtime_data, "calendar", "drives_calendar")])
    else:
        async_add_entities([DonorCalendar(entry.runtime_data, "calendar", "donations")])


class _Calendar(CalendarEntity):
    """Kalendarz z wydarzeniami całodniowymi."""

    def _events(self) -> list[CalendarEvent]:
        raise NotImplementedError

    @property
    def event(self) -> CalendarEvent | None:
        today = dt_util.now().date()
        coming = [e for e in self._events() if e.end > today]
        return min(coming, key=lambda e: e.start) if coming else None

    async def async_get_events(self, hass: HomeAssistant, start_date: datetime, end_date: datetime) -> list[CalendarEvent]:
        start, end = dt_util.as_local(start_date).date(), dt_util.as_local(end_date).date()
        return sorted((e for e in self._events() if e.end > start and e.start <= end), key=lambda e: e.start)


class DriveCalendar(RegionEntity, _Calendar):
    """Akcje poboru krwi w okolicy."""

    def _events(self) -> list[CalendarEvent]:
        return [
            CalendarEvent(
                start=d.day,
                end=d.day + DAY,
                summary=f"Pobór krwi: {d.town or d.centre}" + (f", {d.hours}" if d.hours else ""),
                location=", ".join(p for p in (d.place, d.town) if p),
                description="\n".join(p for p in (d.kind, d.notes, d.signup or d.url) if p),
            )
            for d in self.coordinator.data.drives
        ]


class DonorCalendar(DonorEntity, _Calendar):
    """Donacje, dni wolne i najbliższe możliwe terminy."""

    async def async_get_events(self, hass: HomeAssistant, start_date: datetime, end_date: datetime) -> list[CalendarEvent]:
        """Także przerwy; stan encji ich nie pokazuje, bo zasłoniłyby najbliższe wydarzenie."""
        start, end = dt_util.as_local(start_date).date(), dt_util.as_local(end_date).date()
        donor = self.donor
        pauses = [
            CalendarEvent(start=first, end=last + DAY, summary=f"Przerwa: {', '.join(TYPE_PL[k] for k in kinds)} do {last:%d.%m}")
            for first, last, kinds in rules.breaks(donor.donations, donor.sex, dt_util.now().date())
            if last + DAY > start and first <= end and last >= first
        ]
        return sorted([*await super().async_get_events(hass, start_date, end_date), *pauses], key=lambda e: e.start)

    def _events(self) -> list[CalendarEvent]:
        donor, today = self.donor, dt_util.now().date()
        events = []

        def add(start: date, summary: str, place: str = "", days: int = 1) -> None:
            events.append(CalendarEvent(start=start, end=start + days * DAY, summary=summary, location=place or None))

        for d in donor.donations:
            add(d.day, f"{'Plan: ' if d.planned else ''}donacja, {TYPE_PL[d.kind]} {d.amount}", d.place)
            if donor.entry.options.get(CONF_LEAVE, True):
                add(rules.leave(d)[0], "Zwolnienie z pracy za donację", days=2)
        for kind, when in donor.next_dates(today).items():
            if when and when >= today:
                add(when, f"Można oddać: {TYPE_PL[kind]}")
        return events
