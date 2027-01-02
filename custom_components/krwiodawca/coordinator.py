"""Okolica: zapasy krwi, akcje poboru i stacja użytkownika."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from aiohttp import ClientError
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from . import geo, parsers, station
from .const import (
    CENTRES,
    CONF_DAYS,
    CONF_DISTANCE,
    CONF_DRIVE_CLOSED,
    CONF_EXTRA_TOWNS,
    CONF_EXTRA_VOIV,
    CONF_GROUPS,
    CONF_HOME,
    CONF_LINKS,
    CONF_PLACE,
    CONF_STATION,
    CONF_THRESHOLD,
    CRITICAL,
    DEFAULT_DAYS,
    DEFAULT_DISTANCE,
    DOMAIN,
    GROUPS,
    LEVEL_PL,
    LEVELS,
    REGION_EVENTS_DEFAULT,
    SIGNAL_DRIVES,
    URL_DRIVES,
    URL_GEOCODE,
    URL_LUBLIN_NOW,
    URL_LUBLIN_YEAR,
    URL_STOCK,
)
from .notifier import Notifier, shorten
from .web import async_get_json, async_get_text

_LOGGER = logging.getLogger(__name__)
TICK = timedelta(hours=1)  # co tyle sprawdza, które źródła są do odświeżenia
STOCK_EVERY = timedelta(hours=3)
SOURCES: dict[str, tuple[str, timedelta]] = {  # skąd brać akcje i jak często
    "krwiodawcy.org": (URL_DRIVES, timedelta(hours=6)),
    "RCKiK Lublin, bieżące": (URL_LUBLIN_NOW, timedelta(hours=6)),
    "RCKiK Lublin, plan roczny": (URL_LUBLIN_YEAR, timedelta(hours=24)),
}
MAIN, LUBLIN_NOW, LUBLIN_YEAR = SOURCES
STALE_AFTER = timedelta(days=3)
GEOCODE_PER_RUN = 60
GEOCODE_PAUSE = 1.1  # OpenStreetMap pozwala na jedno zapytanie na sekundę
STATION_EVERY = timedelta(hours=3)
POINTS_EVERY = timedelta(hours=24)  # adresy i stałe godziny zmieniają się rzadko


def describe(drive: parsers.Drive) -> str:
    km = f", {drive.distance:.0f} km" if drive.distance is not None else ""
    return f"{drive.day:%d.%m} {drive.town}, {drive.hours or 'godziny w centrum'}{km}, {drive.place}"


@dataclass
class RegionData:
    """Wynik odczytu dla okolicy."""

    stock: dict[str, parsers.CentreStock] = field(default_factory=dict)
    shortages: list[dict[str, str]] = field(default_factory=list)
    drives: list[parsers.Drive] = field(default_factory=list)
    drives_error: list[str] = field(default_factory=list)
    drives_ready: bool = False
    notices: list[station.Notice] = field(default_factory=list)


class RegionCoordinator(DataUpdateCoordinator[RegionData]):
    """Zapasy krwi i akcje poboru w okolicy."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name="Krwiodawca: okolica", update_interval=TICK)
        options = entry.options
        self.home = options[CONF_HOME]
        self.radius = float(options.get(CONF_DISTANCE, DEFAULT_DISTANCE))
        self.place: dict[str, Any] = options.get(CONF_PLACE, {})
        self.voivodeship = ""
        self.centres: dict[str, int] = {}
        self.nearest: dict[str, int] = {}
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self._saved: dict[str, Any] = {"alerts": None, "places": {}}
        self._closed = False
        self._stock: dict[str, parsers.CentreStock] = {}
        self._stock_at: datetime | None = None
        self._all_drives: list[parsers.Drive] = []
        self._parts: dict[str, list[parsers.Drive]] = {}
        self._fetched: dict[str, datetime] = {}
        self._drives_error: list[str] = []
        self._drives_ready = False
        self._drives_task: asyncio.Task[None] | None = None
        self.station: dict[str, Any] | None = options.get(CONF_STATION)
        self.station_checked: datetime | None = None
        self.station_ok: bool | None = None
        self._notices: list[station.Notice] = []
        self._station_at: datetime | None = None
        self._points_at: datetime | None = None
        self._fresh: set[str] = set()  # akcje, których wcześniej nie było w źródle
        self.notifier = Notifier(hass, entry, REGION_EVENTS_DEFAULT)

    async def _async_setup(self) -> None:
        self._saved.update(await self._store.async_load() or {})
        if self.station and self._saved.get("links_for") != self.station["id"]:
            self._saved.update(links={}, links_for=self.station["id"])
        if self.station and (point := self._saved.get("point")) and point["id"] == self.station["id"]:
            self.station = {**point, "distance": self.station.get("distance")}  # świeższe niż z dnia wyboru
        lat, lon = self.home["latitude"], self.home["longitude"]
        await self.hass.async_add_executor_job(geo.places)
        self.voivodeship = self.place.get("voivodeship") or geo.voivodeship_at(lat, lon)
        self.nearest = dict(geo.nearest_centres(lat, lon))
        centres = {}  # zapasy tylko z województwa użytkownika (i dodatkowo wybranych)
        wanted = {self.voivodeship, *self.config_entry.options.get(CONF_EXTRA_VOIV, [])}
        for name, (voivodeship, clat, clon, _) in CENTRES.items():
            if voivodeship in wanted and name != "Centrum MSWiA":
                centres[name] = round(geo.distance(lat, lon, clat, clon))
        self.centres = dict(sorted(centres.items(), key=lambda c: c[1]))
        reach = geo.MAX_FROM_CENTRE + self.radius
        self._useful = {  # centra, które mogą mieć akcję w zasięgu
            name
            for name, (voivodeship, clat, clon, _) in CENTRES.items()
            if voivodeship in wanted
            or geo.distance(lat, lon, clat, clon) <= reach
            or self.config_entry.options.get(CONF_EXTRA_TOWNS)
        }

    async def _refresh_stock(self) -> None:
        """Zapasy krwi; po nieudanej próbie ponawia za godzinę."""
        now = dt_util.utcnow()
        if self._stock_at and now - self._stock_at < STOCK_EVERY - timedelta(minutes=5):
            return
        try:
            html = await async_get_text(self.hass, URL_STOCK)
        except (ClientError, TimeoutError) as err:
            raise UpdateFailed(f"Nie udało się pobrać zapasów krwi: {err}") from err
        stock = await self.hass.async_add_executor_job(parsers.parse_stock, html)
        if not stock:
            raise UpdateFailed("Strona z zapasami krwi zmieniła układ i nie da się jej odczytać")
        self._stock, self._stock_at = stock, now

    async def _async_update_data(self) -> RegionData:
        await self._refresh_stock()
        data = RegionData(
            stock={name: self._stock[name] for name in self.centres if name in self._stock},
            drives=self._select_drives(),
            drives_error=self._drives_error,
            drives_ready=self._drives_ready,
            notices=self._current_notices(),
        )
        data.shortages = self._shortages(data.stock)
        await self._alert(data)
        return data

    @callback
    def _async_refresh_finished(self) -> None:
        """Wolniejsze źródła ruszają dopiero, gdy zapasy są już gotowe do uzupełnienia."""
        if self.data is None:
            return
        if not self._drives_task or self._drives_task.done():
            self._drives_task = self.config_entry.async_create_background_task(
                self.hass, self._background(), f"{DOMAIN}_drives"
            )

    async def _background(self) -> None:
        """Wolniejsze źródła, po kolei i poza odświeżaniem zapasów."""
        for part in (self._refresh_station, self._refresh_drives):
            try:
                await part()
            except Exception:  # błąd jednej części nie może zatrzymać drugiej
                _LOGGER.exception("Nieoczekiwany błąd przy odświeżaniu danych krwiodawstwa")

    @property
    def links(self) -> dict[str, str]:
        """Profile stacji: poprawione ręcznie mają pierwszeństwo przed znalezionymi; puste pole ukrywa profil."""
        mine = self.config_entry.options.get(CONF_LINKS) or {}
        return {k: v for k, v in {**(self._saved.get("links") or {}), **mine}.items() if v}

    def _current_notices(self) -> list[station.Notice]:
        today = dt_util.now().date()
        return [n for n in self._notices if n.day is None or n.day >= today]

    async def _refresh_station(self) -> None:
        """Godziny i komunikaty wybranej stacji: strona główna centrum i jej podstrony o zmianach."""
        now = dt_util.utcnow()
        if not self.station or (self._station_at and now - self._station_at < STATION_EVERY - timedelta(minutes=5)):
            return
        point, today = self.station, dt_util.now().date()
        run = self.hass.async_add_executor_job
        if not self._points_at or now - self._points_at >= POINTS_EVERY - timedelta(minutes=5):
            try:
                points = await run(station.parse_points, await async_get_text(self.hass, station.URL_POINTS))
            except (ClientError, TimeoutError, ValueError) as err:
                _LOGGER.debug("Nie udało się odświeżyć godzin stacji: %s", err)
            else:
                self._points_at = now
                if same := station.same_point(points, point):
                    point = await self._update_point(same)
        found: dict[str, station.Notice] = {}
        try:
            base, html = await self._station_home(point["url"])
            if (links := await run(station.social, html)) != self._saved.get("links"):
                self._saved["links"] = links
                self._save_later()
            found |= {n.key: n for n in await run(station.parse_notices, html, point, today, True)}
            for url in await run(station.follow, html, base):
                try:
                    page = await async_get_text(self.hass, url)
                except (ClientError, TimeoutError) as err:
                    _LOGGER.debug("Pomijam niedostępną podstronę %s: %s", url, err)
                    found |= {n.key: n for n in self._current_notices()}  # zostają ostatnio znane
                    continue
                found |= {n.key: n for n in await run(station.parse_notices, page, point, today)}
        except (ClientError, TimeoutError) as err:
            if self.station_ok is not False:
                _LOGGER.warning("Nie udało się sprawdzić komunikatów stacji: %s", err)
            self.station_ok = False  # zostają ostatnio znane komunikaty, następna próba za godzinę
        else:
            self._station_at, self.station_checked, self.station_ok = now, now, True
            self._notices = sorted(found.values(), key=lambda n: (n.day or today, n.text))
            await self._announce(point)
        if self.data:
            self.data.notices = self._current_notices()
            self.async_update_listeners()

    async def _update_point(self, same: dict[str, Any]) -> dict[str, Any]:
        """Świeże dane stacji; o zmianie godzin, telefonu albo adresu powiadamia."""
        before = self._saved.get("point") or {}
        self.station = point = {**same, "distance": (self.station or {}).get("distance")}
        if before.get("id") == same["id"] and (changed := station.changes(before, same)):
            await self.notifier.send("station_change", f"Nowe dane stacji: {same['city']}", "\n".join(changed), "dane")
        if before != same:
            self._saved["point"] = same
            self._save_later()
        return point

    async def _station_home(self, url: str) -> tuple[str, str]:
        """Strona główna centrum przez https, a gdy się nie da, pod adresem z listy."""
        base = station.home(url)
        try:
            return base, await async_get_text(self.hass, base)
        except (ClientError, TimeoutError):
            if not url or url == base:
                raise
            return url, await async_get_text(self.hass, url)

    async def _announce(self, point: dict[str, Any]) -> None:
        """Powiadamia o komunikatach, których jeszcze nie było. Pierwszy odczyt stacji też, bo dotyczy przyszłości."""
        known = (self._saved.get("notices") or {}).get(point["id"], [])
        new = [n for n in self._notices if n.key not in known]
        if new:
            await self.notifier.send(
                "station_change", f"Zmiany w Twojej stacji: {point['city']}", shorten([n.text for n in new])
            )
            # pamięta też te, które chwilowo zniknęły ze strony, żeby nie powiadamiać drugi raz
            self._saved["notices"] = {point["id"]: [*known, *(n.key for n in new)][-200:]}
            self._save_later()

    async def _fetch_drives(self, source: str) -> list[parsers.Drive]:
        html = await async_get_text(self.hass, SOURCES[source][0])
        if source == MAIN:
            return await self.hass.async_add_executor_job(parsers.parse_drives, html, self._useful)
        parser = parsers.parse_lublin_now if source == LUBLIN_NOW else parsers.parse_lublin_year
        return await self.hass.async_add_executor_job(parser, html)

    async def _refresh_drives(self) -> None:
        """Akcje pobiera w tle i równolegle, więc nie wstrzymują startu; nieudane źródło ponawia za godzinę."""
        now = dt_util.utcnow()
        due = [
            source
            for source, (_, every) in SOURCES.items()
            if (source == MAIN or "Lublin" in self._useful)
            and (source not in self._fetched or now - self._fetched[source] >= every - timedelta(minutes=5))
        ]
        if not due:
            return
        errors = [e for e in self._drives_error if e not in due]
        for source, result in zip(
            due, await asyncio.gather(*map(self._fetch_drives, due), return_exceptions=True), strict=True
        ):
            if isinstance(result, Exception):  # także nieoczekiwany układ strony: reszta źródeł działa dalej
                if source not in self._drives_error:  # do dziennika raz, nie co godzinę
                    _LOGGER.warning("Nie udało się pobrać akcji (%s): %s", source, result)
                errors.append(source)
            elif isinstance(result, BaseException):
                raise result
            else:
                self._parts[source] = result
                self._fetched[source] = now
        self._drives_error = errors
        common, lublin_now, lublin_year = (self._parts.get(source, []) for source in SOURCES)
        # gdy Lublin trafi do zbiorczego harmonogramu, nie pokazuj akcji podwójnie
        lublin = [] if any(d.centre == "Lublin" for d in common) else parsers.merge_lublin(lublin_now, lublin_year)
        self._all_drives = list({d.key: d for d in [*common, *lublin]}.values())
        self._remember([source for source in due if source not in errors])
        self._drives_ready = self._drives_ready or bool(self._parts)
        missing = await self._locate()
        await self._publish_drives()
        if missing:
            await self._geocode_all(missing)
            await self._publish_drives()

    def _remember(self, sources: list[str]) -> None:
        """Zapamiętuje, co już było w źródle. Pierwszy odczyt źródła nie daje żadnych „nowych” akcji."""
        seen = self._saved.get("seen")
        if not isinstance(seen, dict):
            seen = {}
        today = f"{dt_util.now():%Y%m%d}"
        planned = {(d.day, d.town.casefold()) for d in self._parts.get(LUBLIN_YEAR, [])}
        scope = sorted(self._useful)
        widened = self._saved.get("scope") != scope  # nowe miejsce lub promień: inny zestaw centrów, a nie nowe akcje
        for source in sources:
            drives = self._parts[source]
            if source in seen and not (widened and source == MAIN):
                old = set(seen[source])
                self._fresh |= {
                    d.key
                    for d in drives
                    if d.key not in old and not (source == LUBLIN_NOW and (d.day, d.town.casefold()) in planned)
                }
            else:
                old = set()
            seen[source] = sorted({k for k in old if k[:8] >= today} | {d.key for d in drives if d.key[:8] >= today})
        self._saved["seen"] = seen
        if MAIN in sources:
            self._saved["scope"] = scope

    async def _publish_drives(self) -> None:
        """Pokazuje akcje i powiadamia o nowych, które są w zasięgu."""
        drives = self._select_drives()
        if new := [d for d in drives if d.key in self._fresh]:
            self._fresh -= {d.key for d in new}
            await self.notifier.send("new_drive", "Nowa akcja poboru krwi w pobliżu", shorten([describe(d) for d in new]))
        self._save_later()
        if self.data:
            self.data.drives = drives
            self.data.drives_error = self._drives_error
            self.data.drives_ready = self._drives_ready
            self.async_update_listeners()
            async_dispatcher_send(self.hass, SIGNAL_DRIVES)

    async def async_flush(self) -> None:
        """Przed wyłączeniem zapisuje to, co czekało na zapis."""
        self._closed = True  # stara kopia nie może potem nadpisać danych nowej
        await self._store.async_save(self._saved)

    @callback
    def _save_later(self) -> None:
        if not self._closed:
            self._store.async_delay_save(lambda: self._saved, 5)

    async def _locate(self) -> list[tuple[str, str]]:
        """Współrzędne z bazy; zwraca małe miejscowości, o które trzeba dopytać, od najbliższych."""
        missing = await self.hass.async_add_executor_job(parsers.locate, self._all_drives, self._saved["places"])
        lat, lon = self.home["latitude"], self.home["longitude"]
        away = {m: geo.distance(lat, lon, *CENTRES[m[0]][1:3]) for m in missing}
        near = [m for m in missing if away[m] < geo.MAX_FROM_CENTRE + self.radius]
        return sorted(near, key=away.__getitem__)[:GEOCODE_PER_RUN]

    async def _geocode_all(self, towns: list[tuple[str, str]]) -> None:
        """OpenStreetMap: jedno zapytanie na sekundę, wynik zapamiętany na stałe."""
        cache = self._saved["places"]
        for centre, town in towns:
            await asyncio.sleep(GEOCODE_PAUSE)
            try:
                cache[f"{centre}|{town}"] = await self._geocode(centre, town)
            except (ClientError, TimeoutError, ValueError, KeyError) as err:
                _LOGGER.debug("OpenStreetMap nie odpowiedział dla %s: %s", town, err)
                break
        await self.hass.async_add_executor_job(parsers.locate, self._all_drives, cache)

    async def _geocode(self, centre: str, town: str) -> list[Any] | None:
        voivodeship, clat, clon, _ = CENTRES[centre]
        params = {"q": f"{town}, województwo {voivodeship}, Polska", "format": "jsonv2", "limit": "1", "countrycodes": "pl"}
        hits = await async_get_json(self.hass, URL_GEOCODE, params)
        if not hits:
            return None
        lat, lon = float(hits[0]["lat"]), float(hits[0]["lon"])
        return [lat, lon, voivodeship] if geo.distance(clat, clon, lat, lon) <= geo.MAX_FROM_CENTRE + 50 else None

    def _select_drives(self) -> list[parsers.Drive]:
        options = self.config_entry.options
        voivodeships = set(options.get(CONF_EXTRA_VOIV, []))
        towns = {geo.clean_town(t).casefold() for t in options.get(CONF_EXTRA_TOWNS, [])}
        today = dt_util.now().date()
        chosen = []
        for drive in self._all_drives:
            if drive.day < today or (drive.closed and not options.get(CONF_DRIVE_CLOSED, False)):
                continue
            if drive.lat is not None and drive.lon is not None:
                drive.distance = round(
                    geo.distance(self.home["latitude"], self.home["longitude"], drive.lat, drive.lon), 1
                )
            if (
                (drive.distance is not None and drive.distance <= self.radius)
                or drive.voivodeship in voivodeships
                or geo.clean_town(drive.town).casefold() in towns
            ):
                chosen.append(drive)
        return sorted(chosen, key=lambda d: (d.day, d.distance if d.distance is not None else 9999, d.hours))

    def _shortages(self, stock: dict[str, parsers.CentreStock]) -> list[dict[str, str]]:
        options = self.config_entry.options
        top = LEVELS.index(options.get(CONF_THRESHOLD, CRITICAL))
        now = dt_util.now().replace(tzinfo=None)
        return [
            {"centrum": name, "grupa": group, "poziom": LEVEL_PL[centre.levels[group]]}
            for name, centre in stock.items()
            if CENTRES[name][0] == self.voivodeship  # braki tylko z województwa dawcy
            if centre.read is None or now - centre.read < STALE_AFTER
            for group in options.get(CONF_GROUPS) or GROUPS
            if centre.levels.get(group) in LEVELS[: top + 1]
        ]

    async def _alert(self, data: RegionData) -> None:
        """Powiadamia tylko o zmianach; pierwszy odczyt jest punktem wyjścia."""
        saved, changed = self._saved, False
        current = {f"{s['centrum']} {s['grupa']}": s["poziom"] for s in data.shortages}
        options = self.config_entry.options
        scope = [self.voivodeship, options.get(CONF_THRESHOLD, CRITICAL), sorted(options.get(CONF_GROUPS) or GROUPS)]
        before = saved["alerts"]
        if saved.get("alerts_scope") != scope:  # inne ustawienia to nowy punkt wyjścia, nie poprawa zapasów
            if saved.get("alerts_scope") is not None:
                before = saved["alerts"] = None
            saved["alerts_scope"], changed = scope, True
        now = dt_util.now().replace(tzinfo=None)
        fresh = {name for name, c in data.stock.items() if c.levels and (c.read is None or now - c.read < STALE_AFTER)}
        # bez świeżego odczytu nie wiadomo, czy brak minął, więc zostaje poprzedni stan
        current |= {k: v for k, v in (before or {}).items() if k.rsplit(" ", 1)[0] not in fresh}
        if current != before:
            saved["alerts"], changed = current, True
            if before is not None:
                if new := [f"{key}: {value}" for key, value in current.items() if before.get(key) != value]:
                    await self.notifier.send("shortage", "Brakuje krwi", shorten(new))
                if gone := [key for key in before if key not in current]:
                    await self.notifier.send("shortage_end", "Zapasy krwi się poprawiły", shorten(gone))
        messages = {name: centre.message for name, centre in data.stock.items()}
        old = saved.get("messages")
        if messages != old:
            saved["messages"], changed = {**(old or {}), **messages}, old is None or {**old, **messages} != old
            if old is not None:
                for name, message in messages.items():
                    if message and name in old and old[name] != message:
                        await self.notifier.send("centre_message", f"Komunikat: {name}", message, name)
        if changed:
            self._save_later()

    async def async_daily(self, now: datetime) -> None:
        """Przypomnienie o zbliżających się akcjach."""
        if not self.data:
            return
        day = dt_util.as_local(now).date() + timedelta(days=int(self.config_entry.options.get(CONF_DAYS, DEFAULT_DAYS)))
        tomorrow = dt_util.as_local(now).date() + timedelta(days=1)
        if changes := [n.text for n in self._current_notices() if n.day == tomorrow]:
            await self.notifier.send("station_change", "Jutro zmiana w Twojej stacji krwiodawstwa", shorten(changes), "jutro")
        if coming := [describe(d) for d in self.data.drives if d.day == day]:
            await self.notifier.send("drive_soon", "Zbliża się akcja poboru krwi", shorten(coming))
