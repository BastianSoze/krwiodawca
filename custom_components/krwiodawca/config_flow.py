"""Konfiguracja: okolica (miejsce + odległość) albo dawca."""

from __future__ import annotations

import logging
import re
import smtplib
from datetime import date
from pathlib import Path
from typing import Any

import voluptuous as vol
from aiohttp import ClientError
from homeassistant.components.file_upload import process_uploaded_file
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import selector as sel
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from . import export, mail, station
from .const import (
    BACKUP_DIR,
    COMBO,
    CONF_DAYS,
    CONF_DISTANCE,
    CONF_DRIVE_CLOSED,
    CONF_EARLIER,
    CONF_EMAIL,
    CONF_EVENTS,
    CONF_EXTRA,
    CONF_EXTRA_TOWNS,
    CONF_EXTRA_VOIV,
    CONF_GROUP,
    CONF_GROUPS,
    CONF_HOME,
    CONF_IN_HA,
    CONF_INVITED,
    CONF_KIND,
    CONF_LEAVE,
    CONF_LINKS,
    CONF_LOYALTY,
    CONF_LOYALTY_MODE,
    CONF_LOYALTY_START,
    CONF_LOYALTY_USED,
    CONF_NOTIFY,
    CONF_PERIOD,
    CONF_PERIOD_ENTITY,
    CONF_PLACE,
    CONF_RESTORE,
    CONF_SEX,
    CONF_STATION,
    CONF_TAX,
    CONF_THRESHOLD,
    CONF_TIME,
    CONF_TOWN,
    CRITICAL,
    DEFAULT_DAYS,
    DEFAULT_DISTANCE,
    DEFAULT_EXTRA_PLASMA,
    DEFAULT_ML,
    DEFAULT_TIME,
    DOMAIN,
    DONOR_EVENTS,
    DONOR_EVENTS_DEFAULT,
    FEMALE,
    GROUPS,
    KIND_DONOR,
    KIND_MAIL,
    KIND_REGION,
    KINDS,
    LOW,
    MALE,
    MEDIUM,
    NO_STATION,
    REGION_EVENTS,
    REGION_EVENTS_DEFAULT,
    TYPE_PL,
    VOIVODESHIPS,
    WHOLE,
)
from .donor import DonorData, TooSoonError
from .http import link
from .rules import Donation
from .search import async_search
from .search import label as place_label
from .web import async_get_text

MAX_IMPORT = 1_000_000

_LOGGER = logging.getLogger(__name__)


def _select(options: list[str], key: str | None = None, multiple: bool = False, custom: bool = False) -> sel.SelectSelector:
    config = sel.SelectSelectorConfig(
        options=options, multiple=multiple, custom_value=custom, mode=sel.SelectSelectorMode.DROPDOWN
    )
    if key:
        config["translation_key"] = key
    return sel.SelectSelector(config)


def _number(low: float, high: float, step: float, unit: str | None = None) -> sel.NumberSelector:
    config = sel.NumberSelectorConfig(min=low, max=high, step=step, mode=sel.NumberSelectorMode.BOX)
    if unit:
        config["unit_of_measurement"] = unit
    return sel.NumberSelector(config)


def _phones(hass: HomeAssistant) -> sel.SelectSelector:
    skip = {"notify", "persistent_notification", "send_message"}
    services = hass.services.async_services()
    phones = sorted(s for s in services.get("notify", {}) if s not in skip)
    scripts = sorted(
        f"script.{s}" for s in services.get("script", {}) if re.search(r"telefon|powiadom|phone|notif", s)
    )  # własne skrypty, np. z ciszą nocną
    return _select([*phones, *scripts], multiple=True, custom=True)


def _basic(now: dict[str, Any]) -> dict:
    return {
        vol.Required(CONF_TOWN, default=now.get(CONF_TOWN, vol.UNDEFINED)): sel.TextSelector(),
        vol.Required(CONF_DISTANCE, default=now.get(CONF_DISTANCE, DEFAULT_DISTANCE)): _number(5, 300, 5, "km"),
    }


class _TownSteps:
    """Wspólne kroki: wpisz miejscowość, a gdy jest ich kilka, wybierz właściwą."""

    _input: dict[str, Any]
    _places: list[dict[str, Any]]
    _stations: list[dict[str, Any]]
    _chosen_options: dict[str, Any]

    async def _find(self, user_input: dict[str, Any]) -> ConfigFlowResult | str:
        """Zwraca gotowy krok albo kod błędu."""
        user_input[CONF_TOWN] = user_input[CONF_TOWN].strip()
        self._input = user_input
        try:
            self._places = await async_search(self.hass, user_input[CONF_TOWN])
        except (ClientError, TimeoutError, ValueError, KeyError):
            return "search_failed"
        if not self._places:
            return "not_found"
        if len(self._places) == 1:
            return await self._pick_station(self._options(self._places[0]))
        return await self.async_step_pick()

    async def async_step_pick(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return await self._pick_station(self._options(self._places[int(user_input[CONF_PLACE])]))
        options = [sel.SelectOptionDict(value=str(i), label=place_label(p)) for i, p in enumerate(self._places)]
        picker = sel.SelectSelector(sel.SelectSelectorConfig(options=options, mode=sel.SelectSelectorMode.LIST))
        return self.async_show_form(step_id="pick", data_schema=vol.Schema({vol.Required(CONF_PLACE): picker}))

    def _options(self, place: dict[str, Any]) -> dict[str, Any]:
        home = {"latitude": place["latitude"], "longitude": place["longitude"]}
        return {**self._input, CONF_TOWN: place["town"], CONF_HOME: home, CONF_PLACE: place}

    async def _pick_station(self, options: dict[str, Any]) -> ConfigFlowResult:
        """Szuka stacji w ustawionej odległości od domu."""
        self._chosen_options = options
        home = options[CONF_HOME]
        try:
            html = await async_get_text(self.hass, station.URL_POINTS)
            points = await self.hass.async_add_executor_job(station.parse_points, html)
        except (ClientError, TimeoutError, ValueError) as err:
            _LOGGER.warning("Lista punktów krwiodawstwa nie działa, zostają same centra: %s", err)
            points = station.builtin()
        now = options.get(CONF_STATION)
        self._stations = await self.hass.async_add_executor_job(
            station.nearby, points, home["latitude"], home["longitude"], float(options[CONF_DISTANCE])
        )
        if now and points[0].get("builtin") and now["id"] not in [p["id"] for p in self._stations]:
            self._stations.append(now)  # wybrana wcześniej stacja nie znika przez awarię listy
        return await self.async_step_station()

    async def async_step_station(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            old = (self._chosen_options.get(CONF_STATION) or {}).get("id")
            gone = {CONF_STATION} if old == user_input[CONF_STATION] else {CONF_STATION, CONF_LINKS}
            options = {k: v for k, v in self._chosen_options.items() if k not in gone}
            if point := next((p for p in self._stations if p["id"] == user_input[CONF_STATION]), None):
                options[CONF_STATION] = point
            return self._done(options)
        now = (self._chosen_options.get(CONF_STATION) or {}).get("id")
        ids = [p["id"] for p in self._stations]
        choices = [sel.SelectOptionDict(value=p["id"], label=station.label(p)) for p in self._stations]
        choices.append(sel.SelectOptionDict(value=NO_STATION, label="Bez stacji"))
        picker = sel.SelectSelector(sel.SelectSelectorConfig(options=choices, mode=sel.SelectSelectorMode.LIST))
        schema = vol.Schema({vol.Required(CONF_STATION, default=now if now in ids else choices[0]["value"]): picker})
        return self.async_show_form(step_id="station", data_schema=schema)

    def _done(self, options: dict[str, Any]) -> ConfigFlowResult:
        raise NotImplementedError


def _extra(now: dict[str, Any]) -> vol.Schema:
    yes = sel.BooleanSelector()
    return vol.Schema(
        {
            vol.Optional(CONF_EXTRA_VOIV, default=now.get(CONF_EXTRA_VOIV, [])): _select(VOIVODESHIPS, multiple=True),
            vol.Optional(CONF_EXTRA_TOWNS, default=now.get(CONF_EXTRA_TOWNS, [])): _select([], multiple=True, custom=True),
            vol.Optional(CONF_DRIVE_CLOSED, default=now.get(CONF_DRIVE_CLOSED, False)): yes,
        }
    )


def _notify_schema(hass: HomeAssistant, now: dict[str, Any], region: bool) -> vol.Schema:
    """Jakie powiadomienia, dokąd i o której."""
    events, default = (REGION_EVENTS, REGION_EVENTS_DEFAULT) if region else (DONOR_EVENTS, DONOR_EVENTS_DEFAULT)
    boxes = sel.SelectSelectorConfig(
        options=events, multiple=True, mode=sel.SelectSelectorMode.LIST, translation_key="event"
    )
    fields: dict = {
        vol.Optional(CONF_EVENTS, default=now.get(CONF_EVENTS, default)): sel.SelectSelector(boxes),
        vol.Optional(CONF_NOTIFY, default=now.get(CONF_NOTIFY, [])): _phones(hass),
        vol.Optional(CONF_EMAIL, default=now.get(CONF_EMAIL, [])): sel.TextSelector(
            sel.TextSelectorConfig(type=sel.TextSelectorType.EMAIL, multiple=True)
        ),
        vol.Optional(CONF_IN_HA, default=now.get(CONF_IN_HA, True)): sel.BooleanSelector(),
        vol.Optional(CONF_TIME, default=now.get(CONF_TIME, DEFAULT_TIME)): sel.TimeSelector(),
    }
    if region:
        level, groups = now.get(CONF_THRESHOLD, CRITICAL), now.get(CONF_GROUPS, GROUPS)
        fields |= {
            vol.Optional(CONF_DAYS, default=now.get(CONF_DAYS, DEFAULT_DAYS)): _number(0, 14, 1),
            vol.Optional(CONF_THRESHOLD, default=level): _select([CRITICAL, LOW, MEDIUM], "level"),
            vol.Optional(CONF_GROUPS, default=groups): _select(GROUPS, multiple=True),
        }
    return vol.Schema(fields)


def _email_errors(hass: HomeAssistant, user_input: dict[str, Any]) -> dict[str, str]:
    """Adresy bez spacji i pustych pól; do wysyłki potrzebne jest konto."""
    to = user_input[CONF_EMAIL] = [a.strip() for a in user_input.get(CONF_EMAIL, []) if a.strip()]
    if any(not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", a) for a in to):
        return {CONF_EMAIL: "bad_email"}
    return {CONF_EMAIL: "no_mail"} if to and not mail.account(hass) else {}


def _donor_schema(now: dict[str, Any]) -> dict:
    yes = sel.BooleanSelector()
    return {
        vol.Required(CONF_SEX, default=now.get(CONF_SEX, vol.UNDEFINED)): _select([FEMALE, MALE], "sex"),
        vol.Optional(CONF_GROUP, description={"suggested_value": now.get(CONF_GROUP)}): _select(GROUPS),
        vol.Optional(CONF_EARLIER, default=now.get(CONF_EARLIER, 0)): _number(0, 300, 0.01, "l"),
        vol.Optional(CONF_LEAVE, default=now.get(CONF_LEAVE, True)): yes,
        vol.Optional(CONF_TAX, default=now.get(CONF_TAX, True)): yes,
        vol.Optional(CONF_LOYALTY, default=now.get(CONF_LOYALTY, True)): yes,
    }


def _period_schema(now: dict[str, Any]) -> vol.Schema:
    entity = sel.EntitySelector(sel.EntitySelectorConfig(domain=["sensor", "binary_sensor", "input_boolean"]))
    return vol.Schema(
        {
            vol.Required(CONF_PERIOD, default=now.get(CONF_PERIOD, False)): sel.BooleanSelector(),
            vol.Optional(CONF_PERIOD_ENTITY, description={"suggested_value": now.get(CONF_PERIOD_ENTITY)}): entity,
        }
    )


def _donation_schema(now: Donation | None, delete: bool = False) -> vol.Schema:
    fields: dict = {
        vol.Required("day", default=(now.day if now else dt_util.now().date()).isoformat()): sel.DateSelector(),
        vol.Required("kind", default=now.kind if now else WHOLE): _select(KINDS, "donation_type"),
        vol.Required("ml", default=now.ml if now else DEFAULT_ML[WHOLE]): _number(10, 1000, 1, "ml"),
        vol.Optional("plasma_ml", default=now.plasma_ml if now and now.kind == COMBO else DEFAULT_EXTRA_PLASMA): _number(
            0, 1000, 1, "ml"
        ),
        vol.Optional("doses", default=now.doses if now else 1): _number(0, 3, 0.1),
        vol.Optional("place", description={"suggested_value": now.place if now else ""}): sel.TextSelector(),
    }
    if delete:
        fields[vol.Optional("delete", default=False)] = sel.BooleanSelector()
    return vol.Schema(fields)


class KrwiodawcaFlow(_TownSteps, ConfigFlow, domain=DOMAIN):
    """Dodawanie wpisu."""

    VERSION = 1
    _name: str
    _donor_input: dict[str, Any]
    _backup: Path | None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=[KIND_REGION, KIND_DONOR, KIND_MAIL])

    async def async_step_region(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        await self.async_set_unique_id(KIND_REGION, raise_on_progress=False)
        self._abort_if_unique_id_configured()
        errors = {}
        if user_input is not None:
            result = await self._find(user_input)
            if not isinstance(result, str):
                return result
            errors[CONF_TOWN] = result
        schema = vol.Schema(_basic(user_input or {}))
        return self.async_show_form(step_id="region", data_schema=schema, errors=errors)

    def _done(self, options: dict[str, Any]) -> ConfigFlowResult:
        return self.async_create_entry(title="Krwiodawstwo w okolicy", data={CONF_KIND: KIND_REGION}, options=options)

    async def async_step_donor(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            name = user_input.pop("name").strip()
            await self.async_set_unique_id(f"{KIND_DONOR}_{name.casefold()}", raise_on_progress=False)
            self._abort_if_unique_id_configured()
            self._name, self._donor_input = name, user_input
            if user_input[CONF_SEX] == FEMALE:
                return await self.async_step_period()
            return await self._finish()
        schema = vol.Schema({vol.Required("name"): sel.TextSelector(), **_donor_schema({})})
        return self.async_show_form(step_id="donor", data_schema=schema)

    async def async_step_period(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(step_id="period", data_schema=_period_schema({}))
        self._donor_input |= user_input
        return await self._finish()

    async def _finish(self) -> ConfigFlowResult:
        """Gdy dawca o tym imieniu był wcześniej usunięty, proponuje przywrócenie jego historii."""
        folder = Path(self.hass.config.path(BACKUP_DIR))
        self._backup = await self.hass.async_add_executor_job(export.backups, folder, slugify(self._name))
        if self._backup:
            return await self.async_step_restore()
        return self._create({})

    async def async_step_restore(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self._create({CONF_RESTORE: self._backup.name} if user_input["restore"] else {})
        schema = vol.Schema({vol.Required("restore", default=True): sel.BooleanSelector()})
        return self.async_show_form(
            step_id="restore", data_schema=schema, description_placeholders={"file": self._backup.name}
        )

    async def async_step_mail(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Konto e-mail: przed zapisaniem wysyła na nie wiadomość próbną."""
        await self.async_set_unique_id(KIND_MAIL, raise_on_progress=False)
        self._abort_if_unique_id_configured()
        return await self._mail("mail", {}, user_input)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._mail("reconfigure", dict(self._get_reconfigure_entry().data), user_input)

    async def _mail(self, step: str, now: dict[str, Any], user_input: dict[str, Any] | None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            address, server = user_input["email"].strip(), user_input.pop("server")
            known = mail.server_for(address)
            data = {
                CONF_KIND: KIND_MAIL,
                "email": address,
                "password": user_input.get("password") or now.get("password", ""),
                "host": server.get("host", "").strip() or known or "",
                "port": int(server["port"]) if server.get("host") else 465,
                "security": server["security"] if server.get("host") else mail.SSL,
                "username": server.get("username", "").strip(),
            }
            if "@" not in address:
                errors["email"] = "bad_email"
            elif not data["host"]:
                errors["base"] = "unknown_server"
            else:
                try:
                    await self.hass.async_add_executor_job(
                        mail.send, data, [address], "Krwiodawca: poczta działa", "To wiadomość próbna. Konto e-mail jest gotowe."
                    )
                except smtplib.SMTPAuthenticationError:
                    errors["password"] = "invalid_auth"
                except mail.UnencryptedError:
                    errors["base"] = "unencrypted"
                except (OSError, smtplib.SMTPException, ValueError) as err:
                    _LOGGER.warning("Wiadomość próbna nie wyszła: %s", type(err).__name__)
                    errors["base"] = "cannot_connect"
            if not errors:
                if step == "reconfigure":
                    return self.async_update_reload_and_abort(self._get_reconfigure_entry(), data=data)
                return self.async_create_entry(title="Konto e-mail", data=data)
            now = {**now, **data, "host": server.get("host", "")}
        elif now.get("host") == mail.server_for(now.get("email", "")):
            now = {**now, "host": ""}  # serwer rozpoznany po adresie nie wymaga wpisywania
        text = sel.TextSelectorType
        server_fields = vol.Schema(
            {
                vol.Optional("host", description={"suggested_value": now.get("host")}): sel.TextSelector(),
                vol.Optional("port", default=now.get("port", 465)): _number(1, 65535, 1),
                vol.Optional("security", default=now.get("security", mail.SSL)): _select(mail.SECURITY, "security"),
                vol.Optional("username", description={"suggested_value": now.get("username")}): sel.TextSelector(),
            }
        )
        password = vol.Optional if now.get("password") and step == "reconfigure" else vol.Required
        schema = vol.Schema(
            {
                vol.Required("email", default=now.get("email", vol.UNDEFINED)): sel.TextSelector(
                    sel.TextSelectorConfig(type=text.EMAIL, autocomplete="email")
                ),
                password("password"): sel.TextSelector(sel.TextSelectorConfig(type=text.PASSWORD)),
                vol.Required("server"): section(server_fields, {"collapsed": errors.get("base") is None}),
            }
        )
        return self.async_show_form(step_id=step, data_schema=schema, errors=errors)

    def _create(self, extra: dict[str, str]) -> ConfigFlowResult:
        return self.async_create_entry(
            title=self._name, data={CONF_KIND: KIND_DONOR, **extra}, options=self._donor_input
        )

    @classmethod
    @callback
    def async_supports_options_flow(cls, config_entry: ConfigEntry) -> bool:
        return config_entry.data[CONF_KIND] != KIND_MAIL  # konto zmienia się przez „Skonfiguruj ponownie”

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return RegionOptions() if config_entry.data[CONF_KIND] == KIND_REGION else DonorOptions()


class RegionOptions(_TownSteps, OptionsFlow):
    """Ustawienia okolicy; wszystko poza miejscowością i odległością jest dodatkiem."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="init", menu_options=["area", "notifications", *(["links"] if self.config_entry.options.get(CONF_STATION) else [])])

    async def async_step_notifications(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        now = dict(self.config_entry.options)
        errors: dict[str, str] = {}
        if user_input is not None:
            if not (errors := _email_errors(self.hass, user_input)):
                return self.async_create_entry(data={**now, **user_input})
            now = {**now, **user_input}
        return self.async_show_form(step_id="notifications", data_schema=_notify_schema(self.hass, now, region=True), errors=errors)

    async def async_step_links(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Znalezione profile stacji: można je sprawdzić, poprawić albo wyczyścić."""
        errors: dict[str, str] = {}
        coordinator = getattr(self.config_entry, "runtime_data", None)
        shown = dict(coordinator.links) if coordinator else {}
        if user_input is not None:
            links = {}
            for site in station.SOCIAL:
                value = user_input.get(site, "").strip()
                result = station.profile(value) if value else (site, "")
                if not result or result[0] != site:
                    errors[site] = "bad_link"
                else:
                    links[site] = result[1]
            if not errors:
                return self.async_create_entry(data={**self.config_entry.options, CONF_LINKS: links})
            shown = user_input
        field = sel.TextSelector(sel.TextSelectorConfig(type=sel.TextSelectorType.URL))
        schema = {vol.Optional(site, description={"suggested_value": shown.get(site, "")}): field for site in station.SOCIAL}
        return self.async_show_form(step_id="links", data_schema=vol.Schema(schema), errors=errors)

    async def async_step_area(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        now = dict(self.config_entry.options)
        errors = {}
        if user_input is not None:
            flat = {**now, **user_input.pop(CONF_EXTRA, {}), **user_input}
            if CONF_PLACE in now and flat[CONF_TOWN].strip() == now[CONF_TOWN]:  # ta sama miejscowość
                return await self._pick_station(
                    {**flat, CONF_TOWN: now[CONF_TOWN], CONF_HOME: now[CONF_HOME], CONF_PLACE: now[CONF_PLACE]}
                )
            result = await self._find(flat)
            if not isinstance(result, str):
                return result
            errors[CONF_TOWN] = result
            now.update(flat)
        schema = vol.Schema(
            {**_basic(now), vol.Required(CONF_EXTRA): section(_extra(now), {"collapsed": True})}
        )
        return self.async_show_form(step_id="area", data_schema=schema, errors=errors)

    def _done(self, options: dict[str, Any]) -> ConfigFlowResult:
        return self.async_create_entry(data=options)


class DonorOptions(OptionsFlow):
    """Historia donacji i ustawienia dawcy."""

    _chosen: str
    _new: dict[str, Any]

    @property
    def _donor(self) -> DonorData:
        return self.config_entry.runtime_data

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        options = ["add", "import", "export", "notifications", "settings", "remove_donor"]
        if self._donor.donations:
            options.insert(1, "history")
        return self.async_show_menu(step_id="init", menu_options=options)

    async def _store(self, user_input: dict[str, Any], old: Donation | None = None) -> ConfigFlowResult:
        donation = Donation(
            date.fromisoformat(user_input["day"]),
            user_input["kind"],
            int(user_input["ml"]),
            float(user_input.get("doses", 1)),
            user_input.get("place", "").strip(),
            plasma_ml=int(user_input.get("plasma_ml", 0)) if user_input["kind"] == COMBO else 0,
        )
        if old:
            donation.id = old.id
        try:
            await self._donor.async_put(donation)
        except TooSoonError as err:
            return self.async_show_form(
                step_id="edit" if old else "add",
                data_schema=self.add_suggested_values_to_schema(_donation_schema(old, delete=bool(old)), user_input),
                errors={"day": "too_soon"},
                description_placeholders={"first": f"{err.first:%d.%m.%Y}"},
            )
        return self.async_create_entry(data=dict(self.config_entry.options))

    async def async_step_add(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return await self._store(user_input)
        return self.async_show_form(step_id="add", data_schema=_donation_schema(None))

    async def async_step_import(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors, detail = {}, ""
        if user_input is not None:

            def read() -> bytes:
                with process_uploaded_file(self.hass, user_input["file"]) as path:
                    if path.stat().st_size > MAX_IMPORT:
                        raise ValueError("plik jest za duży")
                    return path.read_bytes()

            try:
                raw = await self.hass.async_add_executor_job(read)
                added = await self._donor.async_import(export.from_csv(raw, dt_util.now().date()))
                return self.async_abort(reason="imported", description_placeholders={"count": str(added)})
            except ValueError as err:
                errors["base"], detail = "bad_file", str(err)
        picker = sel.FileSelector(sel.FileSelectorConfig(accept=".csv,text/csv"))
        return self.async_show_form(
            step_id="import",
            data_schema=vol.Schema({vol.Required("file"): picker}),
            errors=errors,
            description_placeholders={"detail": detail},
        )

    async def async_step_export(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry_id = self.config_entry.entry_id
        return self.async_abort(
            reason="exported",
            description_placeholders={k: link(self.hass, entry_id, k) for k in ("pdf", "csv")},
        )

    async def async_step_history(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._chosen = user_input["donation"]
            return await self.async_step_edit()
        options = [
            sel.SelectOptionDict(
                value=d.id, label=f"{d.day:%d.%m.%Y}, {TYPE_PL[d.kind]}, {d.amount}{' (plan)' if d.planned else ''}"
            )
            for d in reversed(self._donor.donations)
        ]
        schema = vol.Schema({vol.Required("donation"): sel.SelectSelector(sel.SelectSelectorConfig(options=options))})
        return self.async_show_form(step_id="history", data_schema=schema)

    async def async_step_edit(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        old = next((d for d in self._donor.donations if d.id == self._chosen), None)
        if old is None:
            return self.async_abort(reason="missing")
        if user_input is None:
            return self.async_show_form(step_id="edit", data_schema=_donation_schema(old, delete=True))
        if user_input.pop("delete", False):
            return await self.async_step_delete()
        return await self._store(user_input, old)

    async def async_step_delete(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Drugie pytanie przed usunięciem donacji."""
        old = next((d for d in self._donor.donations if d.id == self._chosen), None)
        if old is None:
            return self.async_abort(reason="missing")
        if user_input is None:
            schema = vol.Schema({vol.Required("sure", default=False): sel.BooleanSelector()})
            text = f"{old.day:%d.%m.%Y}, {TYPE_PL[old.kind]}, {old.amount}"
            return self.async_show_form(step_id="delete", data_schema=schema, description_placeholders={"donation": text})
        if not user_input["sure"]:
            return self.async_abort(reason="kept")
        await self._donor.async_remove(old.id)
        return self.async_create_entry(data=dict(self.config_entry.options))

    async def async_step_remove_donor(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Usunięcie dawcy wymaga wpisania jego imienia; historia trafia do kopii."""
        errors, entry = {}, self.config_entry
        if user_input is not None:
            if user_input["name"].strip().casefold() == entry.title.casefold():
                self.hass.async_create_task(self.hass.config_entries.async_remove(entry.entry_id))
                return self.async_abort(reason="removed")
            errors["name"] = "wrong_name"
        return self.async_show_form(
            step_id="remove_donor",
            data_schema=vol.Schema({vol.Required("name"): sel.TextSelector()}),
            errors=errors,
            description_placeholders={"donor": entry.title, "count": str(len(self._donor.donations))},
        )

    async def async_step_notifications(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        now = dict(self.config_entry.options)
        errors: dict[str, str] = {}
        if user_input is not None:
            if not (errors := _email_errors(self.hass, user_input)):
                return self.async_create_entry(data={**now, **user_input})
            now = {**now, **user_input}
        return self.async_show_form(step_id="notifications", data_schema=_notify_schema(self.hass, now, region=False), errors=errors)

    async def async_step_settings(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        now = dict(self.config_entry.options)
        if user_input is not None:
            self._new = {**{k: v for k, v in now.items() if k != CONF_GROUP}, **user_input}
            if self._new[CONF_SEX] == FEMALE:
                return await self.async_step_period()
            return self.async_create_entry(data=self._new)
        schema = vol.Schema(
            {
                **_donor_schema(now),
                vol.Optional(CONF_LOYALTY_MODE, default=now.get(CONF_LOYALTY_MODE, "auto")): _select(
                    ["auto", "on", "off"], "loyalty_mode"
                ),
                vol.Optional(CONF_INVITED, default=now.get(CONF_INVITED, 0)): _number(0, 100, 1),
                vol.Optional(CONF_LOYALTY_START, default=now.get(CONF_LOYALTY_START, "2027-01-01")): sel.DateSelector(),
                vol.Optional(CONF_LOYALTY_USED, default=now.get(CONF_LOYALTY_USED, 0)): _number(0, 1000, 1),
            }
        )
        return self.async_show_form(step_id="settings", data_schema=schema)

    async def async_step_period(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(step_id="period", data_schema=_period_schema(self._new))
        kept = {k: v for k, v in self._new.items() if k != CONF_PERIOD_ENTITY}
        return self.async_create_entry(data={**kept, **user_input})
