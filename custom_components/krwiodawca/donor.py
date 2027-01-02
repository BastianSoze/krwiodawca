"""Dane dawcy: donacje, zniżki, kropelki i przypomnienia."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from aiohttp import ClientError
from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import benefits, export, fuel, loyalty, period, praise, rules, station
from .const import (
    BACKUP_DIR,
    COMBO,
    CONF_EARLIER,
    CONF_KIND,
    CONF_LOYALTY,
    CONF_LOYALTY_MODE,
    CONF_LOYALTY_START,
    CONF_PERIOD,
    CONF_PERIOD_ENTITY,
    CONF_RESTORE,
    CONF_SEX,
    DEFAULT_EXTRA_PLASMA,
    DEFAULT_ML,
    DOMAIN,
    DONOR_EVENTS_DEFAULT,
    FEMALE,
    KIND_REGION,
    PLASMA,
    PLATELETS,
    SIGNAL_DRIVES,
    TYPE_PL,
    TYPES,
    WHOLE,
)
from .coordinator import RegionCoordinator
from .notifier import Notifier
from .web import async_get_text

_LOGGER = logging.getLogger(__name__)
MAX_CHOICES = 30
WEB_EVERY = timedelta(hours=24)
READY = {WHOLE: "whole_ready", PLASMA: "plasma_ready", PLATELETS: "platelets_ready"}
TYPE_ACC = {WHOLE: "krew", PLASMA: "osocze", PLATELETS: "płytki", COMBO: "płytki i osocze"}


class TooSoonError(ServiceValidationError):
    """Plan wypada w przerwie po poprzedniej donacji."""

    def __init__(self, kind: str, first: date) -> None:
        super().__init__(f"Za wcześnie. {TYPE_ACC[kind].capitalize()} możesz oddać najwcześniej {first:%d.%m.%Y}.")
        self.first = first


class DonorData:
    """Donacje jednej osoby: zapis, wyliczenia i przypomnienia."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.donations: list[rules.Donation] = []
        self.form: dict[str, Any] = {"day": dt_util.now().date(), "kind": WHOLE, "drive": None}
        self.amounts: dict[str, float] = {**DEFAULT_ML, "extra_plasma": DEFAULT_EXTRA_PLASMA, "doses": 1}
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self._reminded: dict[str, str] = {}
        self.fuel: dict[str, Any] = {"rates": fuel.KNOWN, "checked": None, "ok": None}
        self.period: dict[str, Any] = {"on": False, "last": None}
        self.program: dict[str, Any] = {"found": None, "checked": None}
        self.notifier = Notifier(hass, entry, DONOR_EVENTS_DEFAULT)
        self._closed = False  # po przeładowaniu historię zapisuje już tylko nowa kopia
        self._level: str | None = None  # ostatni tytuł, o którym dawca już wie
        self.export_timer: CALLBACK_TYPE | None = None
        self._listeners: list[CALLBACK_TYPE] = []

    @property
    def sex(self) -> str:
        return self.entry.options[CONF_SEX]

    async def async_load(self) -> None:
        if saved := await self._store.async_load():
            self.donations = [rules.Donation.from_dict(d) for d in saved["donations"]]
            self._reminded = saved.get("reminded") or {}
            self._level = saved.get("level")
            self.amounts.update(saved.get("amounts") or {})
            self.fuel.update(saved.get("fuel") or {})
            self.program.update(saved.get("program") or {})
            self.period.update(saved.get("period") or {})
        elif name := self.entry.data.get(CONF_RESTORE):  # dawca dodany ponownie, z kopią historii
            path = Path(self.hass.config.path(BACKUP_DIR, Path(name).name))
            try:
                raw = await self.hass.async_add_executor_job(path.read_bytes)
                self.donations = export.from_csv(raw, dt_util.now().date())
            except (OSError, ValueError) as err:
                _LOGGER.error("Nie udało się przywrócić historii z pliku %s: %s", name, err)
                return
            await self._save()

    def _as_dict(self) -> dict[str, Any]:
        return {
            "donations": [d.as_dict() for d in self.donations],
            "reminded": self._reminded,
            "level": self._level,
            "amounts": self.amounts,
            "fuel": self.fuel,
            "program": self.program,
            "period": self.period,
        }

    async def async_flush(self) -> None:
        """Przed wyłączeniem zapisuje to, co czekało na zapis. Później ta kopia nie zapisze już niczego."""
        self._closed = True
        await self._store.async_save(self._as_dict())

    @callback
    def _save_later(self) -> None:
        if not self._closed:
            self._store.async_delay_save(self._as_dict, 5)

    async def _save(self) -> None:
        if self._closed:  # np. sprawdzanie stron zaczęte przed przeładowaniem; nie może nadpisać nowszej historii
            return
        self.donations.sort(key=lambda d: d.day)
        await self._store.async_save(self._as_dict())
        self.refresh()

    @callback
    def refresh(self, *_: Any) -> None:
        for update in list(self._listeners):
            update()

    @callback
    def listen(self, update: CALLBACK_TYPE) -> CALLBACK_TYPE:
        self._listeners.append(update)
        return lambda: self._listeners.remove(update)

    async def async_put(self, donation: rules.Donation) -> None:
        """Dodaje donację albo zastępuje tę o tym samym id. Data w przyszłości = donacja planowana."""
        now = dt_util.now().date()
        if (donation.planned or donation.day > now) and (first := rules.too_soon(donation, self.donations, self.sex)):
            raise TooSoonError(donation.kind, first)
        before = self._title()
        known = any(d.id == donation.id and not d.planned for d in self.donations)  # poprawka, nie nowa donacja
        donation.planned = donation.planned or donation.day > now
        self.donations = [d for d in self.donations if d.id != donation.id]
        # naraz jest tylko jedna zaplanowana, a zapisana donacja zamyka plan z tego dnia lub wcześniejszy
        self.donations = [d for d in self.donations if not (d.planned and (donation.planned or d.day <= donation.day))]
        self.donations.append(donation)
        await self._save()
        if not known:
            await self._celebrate(before, donation)
        await self.async_check_level()
        self._check_gaps(donation)

    @callback
    def _check_gaps(self, donation: rules.Donation | None = None) -> None:
        """Odbytej donacji nie blokuje, bo to historia, ale za krótka przerwa bywa pomyłką w dacie. Poprawka usuwa ostrzeżenie."""
        name, tag = self.entry.title, f"{DOMAIN}_{self.entry.entry_id}"
        close = [(d, first) for d in self.donations if not d.planned and (first := rules.too_soon(d, self.donations, self.sex))]
        if not close:
            persistent_notification.async_dismiss(self.hass, f"{tag}_gap")
        elif donation and not donation.planned and (new := [c for c in close if c[0].day >= donation.day]):
            done, first = new[0]  # dopisana wstecz może też wypaść za blisko następnej
            persistent_notification.async_create(
                self.hass,
                f"Historia jest zapisana, ale przerwa przed donacją z {done.day:%d.%m.%Y} ({TYPE_PL[done.kind]}) wygląda "
                f"na za krótką: według przepisów można było oddać od {first:%d.%m.%Y}. Sprawdź daty i rodzaje.",
                f"{name}: sprawdź datę donacji",
                f"{tag}_gap",
            )
        if (plan := self.planned) and (first := rules.too_soon(plan, self.donations, self.sex)):
            persistent_notification.async_create(
                self.hass,
                f"Plan na {plan.day:%d.%m.%Y} ({TYPE_PL[plan.kind]}) wypada teraz za wcześnie. "
                f"Po zapisanej donacji możesz oddać {TYPE_ACC[plan.kind]} od {first:%d.%m.%Y}. Zmień albo odwołaj plan.",
                f"{name}: plan jest za wcześnie",
                f"{tag}_plan",
            )
        else:
            persistent_notification.async_dismiss(self.hass, f"{tag}_plan")

    @property
    def voivodeship(self) -> str | None:
        """Województwo z wpisu okolicy, jeśli jest."""
        return next((region.voivodeship for region in self._regions() if region.voivodeship), None)

    def _regions(self) -> list[RegionCoordinator]:
        """Wpisy okolicy, także te, które dopiero się uruchamiają: akcje mogą być gotowe wcześniej."""
        return [
            entry.runtime_data
            for entry in self.hass.config_entries.async_entries(DOMAIN)
            if entry.data[CONF_KIND] == KIND_REGION and getattr(entry, "runtime_data", None)
        ]

    def drive_choices(self) -> dict[str, tuple[date, str]]:
        """Najbliższe akcje w okolicy do zaplanowania: opis -> (dzień, miejsce)."""
        today, result = dt_util.now().date(), {}
        first = rules.next_date(WHOLE, self.sex, self.donations, today) or today
        for region in self._regions():
            for drive in region.data.drives if region.data else []:
                if drive.day >= max(today, first) and len(result) < MAX_CHOICES:
                    place = ", ".join(p for p in (drive.town, drive.place) if p)
                    text = f"{drive.day:%d.%m} {place}" + (f", {drive.hours}" if drive.hours else "")
                    result.setdefault(text[:200], (drive.day, f"{place}, {drive.hours}".strip(", ")))
        return result

    @callback
    def choose_drive(self, option: str) -> None:
        """Wybrana akcja wypełnia formularz: dzień akcji i krew pełną, bo tylko ją oddaje się w terenie."""
        if chosen := self.drive_choices().get(option):
            self.form.update(drive=option, day=chosen[0], kind=WHOLE)
            self.refresh()

    @callback
    def set_form(self, key: str, value: Any) -> None:
        """Ręczna zmiana dnia albo rodzaju rezygnuje z wybranej akcji."""
        if self.form[key] != value:
            self.form.update({key: value, "drive": None})
        self.refresh()

    async def async_plan(self) -> None:
        """Planuje donację z formularza: na wybranej akcji albo w ustawionym dniu."""
        day, drive = self.form["day"], self.form.get("drive")
        if drive and drive not in self.drive_choices():
            self.set_form("day", dt_util.now().date())
            raise ServiceValidationError("Tej akcji nie ma już na liście. Wybierz inną")
        if not drive and day <= dt_util.now().date():
            raise ServiceValidationError("Wybierz akcję z listy albo ustaw datę w przyszłości")
        plan = self.from_form()
        plan.planned = True
        await self.async_put(plan)
        self.form.update(day=dt_util.now().date(), drive=None)
        self.refresh()

    async def async_import(self, donations: list[rules.Donation]) -> int:
        """Dopisuje donacje z pliku, pomijając już znane; zwraca liczbę dodanych."""
        new = export.merge(self.donations, donations)
        if new:
            self.donations += new
            await self._save()
            await self.async_check_level()
        return len(new)

    def from_form(self) -> rules.Donation:
        """Donacja z pól na pulpicie."""
        kind, amounts = self.form["kind"], self.amounts
        combo = kind == COMBO
        return rules.Donation(
            self.form["day"],
            kind,
            int(amounts[PLATELETS if combo else kind]),
            amounts["doses"],
            place=chosen[1] if (chosen := self.drive_choices().get(self.form.get("drive") or "")) else "",
            plasma_ml=int(amounts["extra_plasma"]) if combo else 0,
        )

    @callback
    def set_amount(self, key: str, value: float) -> None:
        """Ilość dla krwi, osocza lub płytek; zostaje na kolejne donacje."""
        self.amounts[key] = value
        self._save_later()

    async def async_remove(self, donation_id: str) -> bool:
        left = [d for d in self.donations if d.id != donation_id]
        if len(left) == len(self.donations):
            return False
        self.donations = left
        await self._save()
        await self.async_check_level()
        self._check_gaps()
        return True

    @property
    def planned(self) -> rules.Donation | None:
        return next((d for d in self.donations if d.planned), None)

    async def async_confirm(self) -> bool:
        """Zaplanowana donacja odbyła się."""
        plan = self.planned
        if plan is None or plan.day > dt_util.now().date():
            return False
        before = self._title()
        plan.planned = False
        await self._save()
        await self._celebrate(before, plan)
        await self.async_check_level()
        self._check_gaps()
        return True

    def next_dates(self, today: date) -> dict[str, date | None]:
        return {kind: rules.next_date(kind, self.sex, self.donations, today) for kind in TYPES}

    @property
    def period_enabled(self) -> bool:
        return self.sex == FEMALE and bool(self.entry.options.get(CONF_PERIOD, False))

    def period_status(self, today: date) -> tuple[str, str | None]:
        """Stan i przypomnienie; źródłem jest wskazana encja cyklu albo ręczny przełącznik."""
        if not self.period_enabled:
            return "none", None
        entity = self.entry.options.get(CONF_PERIOD_ENTITY)  # nieobowiązkowe; może nie istnieć
        found = self.hass.states.get(entity) if entity else None
        state = found.state if found and found.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN) else None
        if state is None or self.period["on"]:
            state = "on" if self.period["on"] else None
        last = date.fromisoformat(self.period["last"]) if self.period["last"] else None
        kind = period.status(state, last, today)
        return kind, period.reminder(kind, last)

    @callback
    def set_period(self, on: bool) -> None:
        """Ręczny przełącznik; wyłączenie zapamiętuje ostatni dzień okresu."""
        if self.period["on"] == on:
            return
        self.period.update(on=on, last=dt_util.now().date().isoformat())
        self._save_later()
        self.refresh()

    @callback
    def _seen_period(self, *_: Any) -> None:
        """Dopóki okres trwa, pamięta ostatni dzień, żeby policzyć 3 dni po nim."""
        today = dt_util.now().date()
        if self.period_status(today)[0] == "now" and self.period["last"] != today.isoformat():
            self.period["last"] = today.isoformat()
            self._save_later()
        self.refresh()

    @callback
    def _new_day(self, *_: Any) -> None:
        """Nowy dzień: inne liczby dni, a nieruszona data w formularzu przechodzi na dzisiaj."""
        today = dt_util.now().date()
        if self.form["day"] == today - timedelta(days=1):
            self.form["day"] = today
        self._seen_period()

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        """Codziennie o północy odświeża daty, o wybranej godzinie sprawdza przypomnienia."""
        midnight = async_track_time_change(self.hass, self._new_day, hour=0, minute=0, second=5)
        morning = self.notifier.daily(self._remind)
        rates = async_track_time_interval(self.hass, self.async_check_web, timedelta(hours=1))
        self.entry.async_create_background_task(self.hass, self.async_check_web(), f"{DOMAIN}_web")
        region = async_dispatcher_connect(self.hass, SIGNAL_DRIVES, self.refresh)
        cycle = None
        if self.period_enabled and (entity := self.entry.options.get(CONF_PERIOD_ENTITY)):
            cycle = async_track_state_change_event(self.hass, [entity], self._seen_period)
            self._seen_period()

        def stop() -> None:
            if cycle:
                cycle()
            region()
            midnight()
            morning()
            rates()
            if self.export_timer:
                self.export_timer()

        return stop

    async def async_check_web(self, *_: Any) -> None:
        """Zniżki na paliwo i program z kropelkami: każde raz na dobę, a po nieudanej próbie co godzinę."""

        def due(part: dict[str, Any]) -> bool:
            last = dt_util.parse_datetime(part["checked"] or "")
            return not last or dt_util.utcnow() - last >= WEB_EVERY - timedelta(minutes=5)

        if self.fuel["ok"] is not True or due(self.fuel):
            await self.async_check_fuel()
        homes = {urlsplit(r.station["url"]).hostname for r in self._regions() if r.station and r.station.get("url")}
        if due(self.program) or not homes <= set(self.program.get("tried") or []):
            await self.async_check_program()

    @property
    def edition(self) -> dict[str, Any] | None:
        """Trwająca edycja kropelek: wykryta sama albo włączona ręcznie."""
        options = self.entry.options
        mode = options.get(CONF_LOYALTY_MODE, "auto")
        if mode == "on":
            found = self.program["found"]
            return {"start": options.get(CONF_LOYALTY_START) or "2027-01-01", "rules": found["rules"] if found else loyalty.RULES}
        return self.program["found"] if mode == "auto" else None

    async def _programs(self) -> AsyncIterator[tuple[str, dict[str, Any] | None]]:
        """Kolejne źródła: strona własnej stacji, kampania ogólnopolska, NCK i zapasowe."""
        homes = [station.home(r.station["url"]) for r in self._regions() if r.station and r.station.get("url")]
        run = self.hass.async_add_executor_job
        for url in dict.fromkeys([*homes, *loyalty.PAGES]):
            front = url in homes or url == loyalty.NCK
            try:
                html = await async_get_text(self.hass, url)
                found = await run(loyalty.parse_program, html, front)
                if front and (page := await run(loyalty.link, html, url)):
                    found = await run(loyalty.parse_program, await async_get_text(self.hass, page)) or found
            except (ClientError, TimeoutError, UnicodeError) as err:
                _LOGGER.debug("Nie udało się sprawdzić programu kropelek (%s): %s", url, err)
                continue
            yield url, found

    async def async_check_program(self) -> None:
        """Szuka nowej edycji programu „Każda kropla jest cenna”; dokładny dzień startu ma pierwszeństwo przed latami."""
        today = dt_util.now().date()
        checked: list[str] = []
        found: dict[str, Any] | None = None
        self.program["tried"] = [urlsplit(r.station["url"]).hostname for r in self._regions() if r.station and r.station.get("url")]
        async for url, result in self._programs():
            checked.append(urlsplit(url).hostname or url)
            if result and (found is None or result["exact"]):
                found = {**result, "source": url}
                if result["exact"]:
                    break
        if self._closed:
            return
        if not checked:
            self.refresh()
            return  # nic nie odpowiedziało, następna próba za godzinę
        before = self.program["found"]  # dopiero teraz, bo równoległe sprawdzenie mogło już coś znaleźć
        self.program.update(checked=dt_util.utcnow().isoformat(), sources=checked)
        if found and not found["exact"]:  # znane są tylko lata programu: liczy od dnia, w którym się pojawił
            found["start"] = before["start"] if before else max(found["start"], today.isoformat())
        if found and not (before and before.get("exact") and not found["exact"]):
            self.program["found"] = found
        await self._save()
        if found and before is None:
            start = date.fromisoformat(found["start"])
            running = start <= today
            await self.notifier.send(
                "loyalty_new",
                "Kropelki wróciły!" if running else "Kropelki wracają!",
                f"Nowa edycja „Każda kropla jest cenna” od {start:%d.%m.%Y}. "
                + ("Kropelki liczą się już same. " if running else "Od tego dnia kropelki policzą się same. ")
                + ("" if found["exact"] else "Strona nie podaje dnia startu, więc w razie czego popraw go w ustawieniach. ")
                + "W stacji wypełnij deklarację i weź nową kartę.",
            )

    async def async_check_fuel(self, *_: Any) -> None:
        """Raz na dobę sprawdza zniżki na paliwo; przy błędzie zostają ostatnie znane stawki."""
        rates = None
        try:
            html = await async_get_text(self.hass, fuel.URL_FUEL)
            rates = await self.hass.async_add_executor_job(fuel.parse_fuel, html)
        except (ClientError, TimeoutError) as err:
            if self.fuel["ok"] is not False:  # do dziennika raz, nie co godzinę
                _LOGGER.warning("Nie udało się sprawdzić zniżek na paliwo: %s", err)
        else:
            if rates is None and self.fuel["ok"] is not False:
                _LOGGER.warning("Strona ze zniżkami na paliwo zmieniła układ i nie da się jej odczytać")
        if self._closed:
            return
        if rates is None:
            self.fuel["ok"] = False
            self.refresh()
            return
        old, first = self.fuel["rates"], self.fuel["checked"] is None
        self.fuel = {"rates": rates, "checked": dt_util.utcnow().isoformat(), "ok": True}
        await self._save()
        status = fuel.status_for(self._title())
        if not first and benefits.level(self._title()) >= 0 and (old["orlen"], old["mol"][status]) != (rates["orlen"], rates["mol"][status]):
            await self.notifier.send(
                "fuel_change",
                "Zmieniły się zniżki na paliwo dla dawców",
                f"ORLEN do {fuel.best(rates['orlen'])}, MOL do {fuel.best(rates['mol'][status])} ({status}).",
            )

    async def _remind(self, now: datetime) -> None:
        today = dt_util.as_local(now).date()
        name = self.entry.title
        if (plan := self.planned) and plan.day == today + timedelta(days=1):
            await self.notifier.send(
                "plan_tomorrow", f"{name}: jutro donacja", f"{TYPE_PL[plan.kind].capitalize()} {plan.place}".strip()
            )
        reminded = dict(self._reminded)
        if plan and plan.day < today and reminded.get("plan") != plan.id:
            reminded["plan"] = plan.id
            await self.notifier.send(
                "plan_tomorrow",
                f"{name}: czy donacja się odbyła?",
                f"Plan był na {plan.day:%d.%m.%Y}. Potwierdź donację albo odwołaj plan, żeby terminy się zgadzały.",
                "czy",
            )
        for kind, when in self.next_dates(today).items():
            if not when or not self.notifier.wants(READY[kind]):
                continue
            first, second = when.isoformat(), f"{when.isoformat()} po tygodniu"  # nowa donacja zmienia datę i zaczyna od nowa
            if when - timedelta(days=3) <= today < when + timedelta(days=7) and reminded.get(kind) != first:
                reminded[kind], left = first, (when - today).days
                soon = f"{'jutro' if left == 1 else f'za {left} dni'} możesz" if left > 0 else "możesz już"
                text = f"Termin: {when:%d.%m.%Y}."
            elif today >= when + timedelta(days=7) and reminded.get(kind) != second and not plan:
                reminded[kind], soon = second, "nadal możesz"
                text = f"Możesz od {when:%d.%m.%Y}. To ostatnie przypomnienie."
            else:
                continue
            await self.notifier.send(
                READY[kind],
                f"{name}: {soon} oddać {TYPE_ACC[kind]}",
                " ".join(filter(None, [text, "O zakwalifikowaniu decyduje lekarz.", self.period_status(today)[1]])),
            )
        season = (2, 15) <= (today.month, today.day) <= (4, 30)
        if season and reminded.get("tax") != str(today.year) and self.notifier.wants("tax_time"):
            info = rules.tax(self.donations, today.year - 1, today)
            if info["amount"]:
                reminded["tax"] = str(today.year)
                amount = f"{info['amount']:.2f}".replace(".", ",")
                await self.notifier.send(
                    "tax_time",
                    f"{name}: ulga dla krwiodawcy",
                    f"Za {today.year - 1} rok możesz odliczyć od dochodu {amount} zł. "
                    "Weź zaświadczenie z centrum. Termin PIT: 30 kwietnia.",
                )
        if reminded != self._reminded:
            self._reminded = reminded
            await self._save()

    def _title(self) -> str:
        today = dt_util.now().date()
        litres = self.entry.options.get(CONF_EARLIER, 0) + sum(map(rules.badge_ml, rules.done(self.donations, today))) / 1000
        return rules.badge(self.sex, litres)["title"]

    def praises(self, today: date) -> list[dict[str, Any]]:
        return praise.for_donations(self.donations, self.sex, self.entry.options.get(CONF_EARLIER, 0), today)

    async def async_check_level(self) -> None:
        """Po zmianie donacji i po starcie, bo litry oddane wcześniej wpisuje się w ustawieniach."""
        before, now = self._level, self._title()
        if before == now:
            return
        self._level = now
        await self._save()
        if before is not None:  # przy pierwszym uruchomieniu nic się nie odblokowało
            await self._announce(before, now)

    async def _announce(self, before: str, after: str) -> None:
        """Mówi, jakie zniżki i oferty właśnie się odblokowały."""
        if benefits.level(after) <= benefits.level(before):
            return
        new = benefits.unlocked(before, after, self.voivodeship)
        rates, had, status = self.fuel["rates"], fuel.status_for(before), fuel.status_for(after)
        if benefits.level(before) < 0:
            new.append(f"Paliwo: ORLEN do {fuel.best(rates['orlen'])}, MOL do {fuel.best(rates['mol'][status])}")
        elif had != status:
            new.append(f"Wyższa zniżka na paliwo w MOL: do {fuel.best(rates['mol'][status])}")
        if new and self.entry.options.get(CONF_LOYALTY, True):
            await self.notifier.send(
                "unlocked", f"{self.entry.title}: odblokowane zniżki", f"Masz już tytuł: {after}.\n" + "\n".join(f"• {n}" for n in new)
            )

    async def _celebrate(self, before: str, donation: rules.Donation) -> None:
        """Pochwała i odznaka po świeżej donacji; uzupełnianie starej historii nie powiadamia."""
        today = dt_util.now().date()
        if donation.planned or today - donation.day > timedelta(days=7):
            return
        mine = next((p for p in self.praises(today) if p["id"] == donation.id), None)
        if mine:
            await self.notifier.send("praise", f"Brawo, {self.entry.title}!", mine["text"])
        after = self._title()
        if after != before:
            message = praise.BADGE[after]
            if after != "Honorowy Dawca Krwi":
                message += " Zapytaj w centrum lub PCK o odznakę i legitymację."
            await self.notifier.send("badge_reached", f"{self.entry.title}: {after}", message)
