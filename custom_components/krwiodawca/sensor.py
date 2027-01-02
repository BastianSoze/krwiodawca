"""Sensory zapasów, akcji i dawcy."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import benefits, fuel, loyalty, praise, rules, station
from .const import (
    ALL_LEVELS,
    CENTRES,
    CONF_EARLIER,
    CONF_GROUP,
    CONF_GROUPS,
    CONF_INVITED,
    CONF_KIND,
    CONF_LEAVE,
    CONF_LOYALTY,
    CONF_LOYALTY_USED,
    CONF_TAX,
    GROUPS,
    KIND_REGION,
    KINDS,
    LEVEL_PL,
    LEVELS,
    TYPE_PL,
    TYPES,
    UNKNOWN,
    WHOLE,
)
from .coordinator import RegionCoordinator
from .donor import DonorData
from .entity import DonorEntity, RegionEntity

MAX_LISTED = 20


def _forget(hass: HomeAssistant, entry: ConfigEntry, keys: set[str]) -> None:
    """Usuwa z rejestru czujniki, które użytkownik wyłączył albo które są spoza województwa."""
    registry = er.async_get(hass)
    for known in er.async_entries_for_config_entry(registry, entry.entry_id):
        if known.domain == "sensor" and known.unique_id.removeprefix(f"{entry.entry_id}_") in keys:
            registry.async_remove(known.entity_id)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    if entry.data[CONF_KIND] == KIND_REGION:
        coordinator: RegionCoordinator = entry.runtime_data
        if not coordinator.station:
            _forget(hass, entry, {"station"})
        _forget(hass, entry, {f"stock_{c}" for c in CENTRES} - {f"stock_{c}" for c in coordinator.centres})
        async_add_entities(
            [
                *(StockSensor(coordinator, name) for name in coordinator.centres),
                ShortageSensor(coordinator, "sensor", "shortages"),
                DriveSensor(coordinator, "sensor", "next_drive"),
                DriveCountSensor(coordinator, "sensor", "drives"),
                VoivodeshipSensor(coordinator, "sensor", "voivodeship"),
                *([StationSensor(coordinator, "sensor", "station")] if coordinator.station else []),
            ]
        )
        return
    hidden = {d.key for d in DONOR_SENSORS if d.option and not entry.options.get(d.option, True)}
    if not entry.runtime_data.period_enabled:
        hidden.add("period")
    _forget(hass, entry, hidden)
    async_add_entities(DonorSensor(entry.runtime_data, d) for d in DONOR_SENSORS if d.key not in hidden)


class StockSensor(RegionEntity, SensorEntity):
    """Najniższy poziom zapasów w centrum (dla obserwowanych grup); grupy są w atrybutach."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ALL_LEVELS
    _unrecorded_attributes = frozenset({"odczyt", "opis_centrum", "poziomy", "komunikat", "strona"})

    def __init__(self, coordinator: RegionCoordinator, centre: str) -> None:
        super().__init__(coordinator, "sensor", f"stock_{centre}")
        self._attr_translation_key = "stock"
        self._attr_translation_placeholders = {"centre": centre}
        self.centre = centre

    @property
    def _stock(self):
        return self.coordinator.data.stock.get(self.centre)

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success and self._stock is not None

    @property
    def native_value(self) -> str | None:
        if not (stock := self._stock):
            return None
        watched = self.coordinator.config_entry.options.get(CONF_GROUPS) or GROUPS
        known = [stock.levels[g] for g in watched if stock.levels.get(g) in LEVELS]
        if known:
            return min(known, key=LEVELS.index)
        return next((stock.levels[g] for g in watched if g in stock.levels), UNKNOWN)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        if not (stock := self._stock):
            return {}
        voivodeship, _, _, url = CENTRES[self.centre]
        return {
            "centrum": self.centre,
            "województwo": voivodeship,
            "odległość_km": self.coordinator.centres[self.centre],
            "grupy": {g: LEVEL_PL[v] for g, v in stock.levels.items()},
            "poziomy": stock.levels,
            "opis_centrum": stock.labels,
            "płytki": {g: LEVEL_PL[v] for g, v in stock.platelets.items()} or None,
            "komunikat": stock.message or None,
            "odczyt": stock.read.replace(tzinfo=dt_util.get_default_time_zone()) if stock.read else None,
            "strona": url,
        }


class ShortageSensor(RegionEntity, SensorEntity):
    """Liczba braków w obserwowanych centrach."""

    @property
    def available(self) -> bool:
        return self.coordinator.last_update_success

    @property
    def native_value(self) -> int:
        return len(self.coordinator.data.shortages)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"braki": self.coordinator.data.shortages}


def drive_dict(drive) -> dict[str, Any]:
    return {
        "data": drive.day.isoformat(),
        "miejscowość": drive.town,
        "miejsce": drive.place,
        "godziny": drive.hours,
        "rodzaj": drive.kind,
        "odległość_km": drive.distance,
        "centrum": drive.centre,
        "uwagi": drive.notes or None,
        "link": drive.signup or drive.url or None,
    }


class DriveSensor(RegionEntity, SensorEntity):
    """Najbliższa w czasie akcja poboru."""

    _attr_device_class = SensorDeviceClass.DATE

    @property
    def native_value(self) -> date | None:
        drives = self.coordinator.data.drives
        return drives[0].day if drives else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        drives = self.coordinator.data.drives
        return drive_dict(drives[0]) if drives else {}


class DriveCountSensor(RegionEntity, SensorEntity):
    """Liczba akcji w okolicy i lista najbliższych."""

    _unrecorded_attributes = frozenset({"akcje"})

    @property
    def native_value(self) -> int | None:
        data = self.coordinator.data
        return len(data.drives) if data.drives_ready else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data
        return {
            "promień_km": self.coordinator.radius,
            "akcje": [drive_dict(d) for d in data.drives[:MAX_LISTED]],
            "niedostępne_źródła": data.drives_error or None,
        }


class StationSensor(RegionEntity, SensorEntity):
    """Stacja użytkownika: czy dziś pracuje normalnie i co się zmieni."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["normal", "changed", "closed", "holiday"]
    _unrecorded_attributes = frozenset({"godziny", "sprawdzono"})

    @property
    def native_value(self) -> str | None:
        if not self.coordinator.station_checked:
            return None  # jeszcze nic nie sprawdzono, więc nie udaje, że jest bez zmian
        today = [n for n in self.coordinator.data.notices if n.day == dt_util.now().date()]
        if any(n.closed for n in today):
            return "closed"
        if today:
            return "changed"
        return "holiday" if station.holiday(dt_util.now().date()) else "normal"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        point = self.coordinator.station
        closed = {n.day for n in self.coordinator.data.notices if n.closed}
        return {
            "nazwa": point["name"],
            "adres": point["address"],
            "telefon": point["phone"],
            "telefony": point.get("phones"),
            "dziś": station.hours_on(point, dt_util.now().date(), dt_util.now().date() in closed),
            "jutro": station.hours_on(point, dt_util.now().date() + timedelta(days=1), dt_util.now().date() + timedelta(days=1) in closed),
            "odległość_km": point.get("distance"),
            "godziny": point["hours"],
            "zmiany": [n.as_dict() for n in self.coordinator.data.notices],
            "strona": point["url"],
            "profile": self.coordinator.links,
            "sprawdzono": self.coordinator.station_checked,
            "odczyt_udany": self.coordinator.station_ok,
        }


class VoivodeshipSensor(RegionEntity, SensorEntity):
    """Województwo i najbliższe centra ustalone z miejsca zamieszkania."""

    @property
    def native_value(self) -> str:
        return self.coordinator.voivodeship

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        place = self.coordinator.place
        return {
            "miejscowość": place.get("town"),
            "gmina": place.get("gmina") or None,
            "powiat": place.get("powiat"),
            "najbliższe_centra_km": self.coordinator.nearest,
        }


@dataclass(frozen=True, kw_only=True)
class DonorDescription(SensorEntityDescription):
    """Opis sensora dawcy."""

    value: Callable[[DonorData, date], Any]
    attrs: Callable[[DonorData, date], dict[str, Any]] = lambda donor, today: {}
    option: str | None = None


def _last(donor: DonorData, today: date) -> rules.Donation | None:
    past = rules.done(donor.donations, today)
    return past[-1] if past else None


def _litres(donor: DonorData, today: date) -> float:
    done = rules.done(donor.donations, today)
    return round(donor.entry.options.get(CONF_EARLIER, 0) + sum(map(rules.badge_ml, done)) / 1000, 3)


def _by_kind(donor: DonorData, today: date) -> dict[str, Any]:
    done = rules.done(donor.donations, today)
    return {
        "wcześniej_l": donor.entry.options.get(CONF_EARLIER, 0),
        "według_rodzaju_ml": {TYPE_PL[k]: sum(d.parts.get(k, 0) for d in done) for k in TYPES},
        "liczba_donacji": {TYPE_PL[k]: sum(1 for d in done if d.kind == k) for k in KINDS},
        "historia": [
            {"data": d.day.isoformat(), "rodzaj": TYPE_PL[d.kind], "ml": d.total, "ilość": d.amount, "miejsce": d.place, "id": d.id}
            for d in reversed(done[-MAX_LISTED:])
        ],
    }


def _praise_value(donor: DonorData, today: date) -> str:
    given = donor.praises(today)
    return given[-1]["text"] if given else praise.EMPTY


def _praise_attrs(donor: DonorData, today: date) -> dict[str, Any]:
    given = donor.praises(today)
    badges = [p for p in given if p["badge"]]
    return {
        "odznaka": badges[-1]["badge"] if badges else None,
        "za_odznakę": badges[-1]["badge_text"] if badges else praise.BADGE.get(
            rules.badge(donor.sex, _litres(donor, today))["title"]
        ),
        "wszystkie": [
            {"data": p["day"].isoformat(), "rodzaj": TYPE_PL[p["kind"]], "pochwała": p["text"], "odznaka": p["badge"], "za_odznakę": p["badge_text"]}
            for p in reversed(given[-MAX_LISTED:])
        ],
    }


def _next_attrs(kind: str) -> Callable[[DonorData, date], dict[str, Any]]:
    def attrs(donor: DonorData, today: date) -> dict[str, Any]:
        when = rules.next_date(kind, donor.sex, donor.donations, today)
        return {
            "za_dni": max(0, (when - today).days) if when else None,
            "można_już": when is None or when <= today,
            "w_12_miesięcy": rules.count_year(kind, donor.donations, today),
            "limit_12_miesięcy": rules.year_limit(kind, donor.sex),
            "uwaga": "O dopuszczeniu do donacji zawsze decyduje lekarz w centrum.",
        }

    return attrs


def _badge_attrs(donor: DonorData, today: date) -> dict[str, Any]:
    litres = _litres(donor, today)
    info = rules.badge(donor.sex, litres)
    return {
        "litry_do_odznaki": litres,
        "następna": info["next"],
        "próg_l": info["threshold"],
        "brakuje_l": info["missing"],
        "brakuje_donacji_krwi_pełnej": -(-int(info["missing"] * 1000) // 450),
        "legitymacja_hdk": "Legitymację Honorowego Dawcy Krwi wydaje centrum krwiodawstwa.",
        "legitymacja_zhdk": (
            "Odznakę i legitymację Zasłużonego HDK wydaje Polski Czerwony Krzyż na podstawie danych z centrum. "
            "Wniosek jest bezpłatny: PCK, klub HDK albo centrum krwiodawstwa."
        ),
        "wniosek": "https://www.gov.pl/web/zdrowie/uzyskaj-tytul-zasluzonego-honorowego-dawcy-krwi-1",
    }


def _leave_for(donor: DonorData, today: date) -> rules.Donation | None:
    plan = donor.planned
    return plan if plan and plan.day >= today else _last(donor, today)


def _leave_value(donor: DonorData, today: date) -> str | None:
    if not (donation := _leave_for(donor, today)):
        return None
    start, end = rules.leave(donation)
    return f"{start:%d.%m} – {end:%d.%m.%Y}"


def _leave_attrs(donor: DonorData, today: date) -> dict[str, Any]:
    donation = _leave_for(donor, today)
    start, end = rules.leave(donation) if donation else (None, None)
    return {
        "od": start,
        "do": end,
        "dotyczy": None if not donation else ("planowanej donacji" if donation.planned else "ostatniej donacji"),
        "trwa_dziś": bool(donation and not donation.planned and start <= today <= end),
        "zasady": (
            "Płatne zwolnienie obejmuje dzień oddania krwi lub składnika i następny dzień kalendarzowy, "
            "także gdy jest on wolny w grafiku."
        ),
        "bez_donacji": "Gdy lekarz nie dopuści do oddania, zwolnienie obejmuje tylko czas badań.",
        "dokument": "Zaświadczenie z centrum krwiodawstwa dla pracodawcy.",
        "podstawa": "art. 9 ustawy o publicznej służbie krwi",
    }


def _tax_value(offset: int) -> Callable[[DonorData, date], float]:
    return lambda donor, today: rules.tax(donor.donations, today.year + offset, today)["amount"]


def _tax_attrs(offset: int) -> Callable[[DonorData, date], dict[str, Any]]:
    def attrs(donor: DonorData, today: date) -> dict[str, Any]:
        year = today.year + offset
        info = rules.tax(donor.donations, year, today)
        return {
            "rok": year,
            "litry": info["litres"],
            "stawka_za_litr": info["rate"],
            "ilość_ml": {TYPE_PL[k]: v for k, v in info["by_kind_ml"].items()},
            "kwota_według_rodzaju": {TYPE_PL[k]: v for k, v in info["by_kind_pln"].items()},
            "mniej_podatku_przy_12_proc": info["saving_12"],
            "mniej_podatku_przy_32_proc": info["saving_32"],
            "limit": "6% dochodu, razem z innymi darowiznami",
            "dochód_potrzebny_na_całość": info["income_needed"],
            "jak": "PIT/O do PIT-37, PIT-36 lub PIT-28, na podstawie zaświadczenia z centrum",
            "termin": info["deadline"],
        }

    return attrs


def _drops(donor: DonorData, today: date) -> int:
    """Kropelki zebrane w trwającej edycji; poza edycją 0."""
    if not (edition := donor.edition) or edition["start"] > today.isoformat():
        return 0
    start, table = date.fromisoformat(edition["start"]), edition["rules"]
    total = sum(rules.drops(d, donor.sex, table) for d in rules.done(donor.donations, today) if d.day >= start)
    options = donor.entry.options
    invited = min(int(options.get(CONF_INVITED, 0)), table["invite_limit"]) * table["invite"]
    return total + invited - int(options.get(CONF_LOYALTY_USED, 0))


def _drops_attrs(donor: DonorData, today: date) -> dict[str, Any]:
    edition = donor.edition
    table = edition["rules"] if edition else loyalty.RULES
    running = edition is not None and edition["start"] <= today.isoformat()
    return {
        "program_trwa": running,
        "liczone_od": edition["start"] if edition else None,
        "za_krew_pełną": table[donor.sex],
        "za_płytki": table["platelets"],
        "za_osocze": table["plasma"],
        "za_zaproszoną_osobę": f"{table['invite']}, najwyżej {table['invite_limit']} rocznie",
        "program": (
            f"Trwa edycja od {date.fromisoformat(edition['start']):%d.%m.%Y}, kropelki dopisują się same."
            if running
            else f"Nowa edycja rusza {date.fromisoformat(edition['start']):%d.%m.%Y}. Od tego dnia kropelki policzą się same."
            if edition
            else "II edycja „Każda kropla jest cenna” skończyła się 31.12.2026. Dodatek raz na dobę sprawdza, "
            "czy ruszyła nowa, i wtedy sam zacznie liczyć kropelki."
        ),
        "sprawdzono": donor.program["checked"],
        "sprawdzone_strony": donor.program.get("sources"),
        "więcej": edition["source"] if edition and edition.get("source") else loyalty.CAMPAIGN,
    }


def _benefits(donor: DonorData, today: date) -> list[dict[str, Any]]:
    return benefits.listing(rules.badge(donor.sex, _litres(donor, today))["title"], donor.voivodeship)


def _mol_until(donor: DonorData, today: date) -> date | None:
    """HDK bez odznaki ma zniżkę MOL przez 3 miesiące od ostatniej donacji."""
    if not (last := _last(donor, today)):
        return None
    month = last.day.month + 3
    year, month = last.day.year + (month - 1) // 12, (month - 1) % 12 + 1
    for day in range(last.day.day, 27, -1):
        try:
            return date(year, month, day)
        except ValueError:
            continue
    return date(year, month, last.day.day)


def _fuel_value(donor: DonorData, today: date) -> str | None:
    if not _litres(donor, today):
        return None  # zniżki są dla dawców, więc pojawią się po pierwszej donacji
    rates = donor.fuel["rates"]
    status = fuel.status_for(rules.badge(donor.sex, _litres(donor, today))["title"])
    return f"ORLEN do {fuel.best(rates['orlen'])}, MOL do {fuel.best(rates['mol'][status])}"


def _fuel_attrs(donor: DonorData, today: date) -> dict[str, Any]:
    if not _litres(donor, today):
        return {"odblokowane": False}
    rates = donor.fuel["rates"]
    status = fuel.status_for(rules.badge(donor.sex, _litres(donor, today))["title"])
    until = _mol_until(donor, today) if status == fuel.HDK else None
    if status != fuel.HDK:
        mol = "Zniżka według odznaki, bez limitu 3 miesięcy."
    elif until is None:
        mol = "Zniżka działa przez 3 miesiące po donacji."
    elif until >= today:
        mol = f"Ważna do {until:%d.%m.%Y} (3 miesiące po donacji)."
    else:
        mol = "Wygasła. Wróci na 3 miesiące po kolejnej donacji."
    return {
        "odblokowane": True,
        "status": status,
        "orlen": rates["orlen"],
        "mol": rates["mol"][status],
        "orlen_do": fuel.best(rates["orlen"]),
        "mol_do": fuel.best(rates["mol"][status]),
        "mol_ważność": mol,
        "mol_ważna_do": until,
        "łączenie": "Zniżka dawcy zwykle nie sumuje się z kuponami i innymi promocjami. Naliczy się jedna, więc porównaj w aplikacji.",
        "jak": "Zgłoszenie przez Stowarzyszenie HDK w Rydułtowach, potem aplikacje ORLEN Vitay i MOL Move.",
        "zgłoszenie": fuel.URL_APPLY,
        "źródło": fuel.URL_FUEL,
        "stawki_z_dnia": rates["updated"],
        "sprawdzono": donor.fuel["checked"],
        "odczyt_udany": donor.fuel["ok"],
    }


DONOR_SENSORS: tuple[DonorDescription, ...] = (
    DonorDescription(
        key="last_donation",
        device_class=SensorDeviceClass.DATE,
        value=lambda donor, today: d.day if (d := _last(donor, today)) else None,
        attrs=lambda donor, today: {
            "rodzaj": TYPE_PL[d.kind], "ml": d.total, "ilość": d.amount, "miejsce": d.place or None
        } if (d := _last(donor, today)) else {},
    ),
    *(
        DonorDescription(
            key=f"next_{kind}",
            device_class=SensorDeviceClass.DATE,
            value=lambda donor, today, kind=kind: rules.next_date(kind, donor.sex, donor.donations, today),
            attrs=_next_attrs(kind),
        )
        for kind in TYPES
    ),
    DonorDescription(
        key="planned",
        device_class=SensorDeviceClass.DATE,
        value=lambda donor, today: donor.planned.day if donor.planned else None,
        attrs=lambda donor, today: {
            "rodzaj": TYPE_PL[p.kind],
            "ml": p.total,
            "ilość": p.amount,
            "miejsce": p.place or None,
            "za_wcześnie": bool((first := rules.next_date(p.kind, donor.sex, donor.donations, today)) and p.day < first),
        } if (p := donor.planned) else {},
    ),
    DonorDescription(
        key="total",
        native_unit_of_measurement=UnitOfVolume.LITERS,
        device_class=SensorDeviceClass.VOLUME,
        suggested_display_precision=2,
        value=lambda donor, today: round(  # razem z litrami oddanymi wcześniej, wpisanymi jedną liczbą
            donor.entry.options.get(CONF_EARLIER, 0) + sum(d.total for d in rules.done(donor.donations, today)) / 1000, 3
        ),
        attrs=_by_kind,
    ),
    DonorDescription(
        key="badge",
        value=lambda donor, today: rules.badge(donor.sex, _litres(donor, today))["title"],
        attrs=_badge_attrs,
    ),
    DonorDescription(key="praise", value=_praise_value, attrs=_praise_attrs),
    DonorDescription(key="leave", value=_leave_value, attrs=_leave_attrs, option=CONF_LEAVE),
    DonorDescription(
        key="tax_this_year",
        native_unit_of_measurement="PLN",
        device_class=SensorDeviceClass.MONETARY,
        suggested_display_precision=2,
        value=_tax_value(0),
        attrs=_tax_attrs(0),
        option=CONF_TAX,
    ),
    DonorDescription(
        key="tax_last_year",
        native_unit_of_measurement="PLN",
        device_class=SensorDeviceClass.MONETARY,
        suggested_display_precision=2,
        value=_tax_value(-1),
        attrs=_tax_attrs(-1),
        option=CONF_TAX,
    ),
    DonorDescription(key="drops", value=_drops, attrs=_drops_attrs, option=CONF_LOYALTY),
    DonorDescription(key="fuel", value=_fuel_value, attrs=_fuel_attrs, option=CONF_LOYALTY),
    DonorDescription(
        key="period",
        device_class=SensorDeviceClass.ENUM,
        options=["none", "now", "after", "pregnancy"],
        value=lambda donor, today: donor.period_status(today)[0],
        attrs=lambda donor, today: {"przypomnienie": donor.period_status(today)[1]},
    ),
    DonorDescription(
        key="benefits",
        value=lambda donor, today: len(_benefits(donor, today)),
        attrs=lambda donor, today: {"dostępne": _benefits(donor, today), "stan_na": benefits.AS_OF},
        option=CONF_LOYALTY,
    ),
    DonorDescription(
        key="rules",
        value=lambda donor, today: f"Krew pełna najwyżej {rules.year_limit(WHOLE, donor.sex)} razy w roku",
        attrs=lambda donor, today: {**rules.guide(donor.sex), "podstawa": "Dz.U. 2025 poz. 756", "decyzja": "O donacji zawsze decyduje lekarz."},
    ),
    DonorDescription(key="blood_group", value=lambda donor, today: donor.entry.options.get(CONF_GROUP)),
)


class DonorSensor(DonorEntity, SensorEntity):
    """Sensor wyliczany z historii donacji."""

    entity_description: DonorDescription
    _unrecorded_attributes = frozenset({"historia", "dostępne", "przed_donacją", "wymagania", "jak_często", "dodatkowo", "wszystkie", "zasady", "program", "sprawdzono", "sprawdzone_strony", "legitymacja_hdk", "legitymacja_zhdk"})

    def __init__(self, donor: DonorData, description: DonorDescription) -> None:
        super().__init__(donor, "sensor", description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        return self.entity_description.value(self.donor, dt_util.now().date())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self.entity_description.attrs(self.donor, dt_util.now().date())
