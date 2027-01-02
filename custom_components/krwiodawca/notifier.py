"""Powiadomienia wybrane przez użytkownika."""

from __future__ import annotations

import logging
import re
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import (
    async_track_time_change,
)
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from . import mail
from .const import (
    CONF_EMAIL,
    CONF_EVENTS,
    CONF_IN_HA,
    CONF_NOTIFY,
    CONF_TIME,
    DEFAULT_TIME,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)
COMMAND = re.compile(r"\s*(command_|clear_|remove_|delete_|request_|update_|TTS\b)", re.I)



def plain(text: str) -> str:
    """Tekst z cudzej strony nie może udawać linku ani obrazka w powiadomieniu Home Assistant."""
    return re.sub(r"([\\\[\]<`])", r"\\\1", text)


class Notifier:
    """Wysyła tylko te powiadomienia, które użytkownik włączył, i tylko tam, gdzie chce."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, default: list[str]) -> None:
        self.hass = hass
        self.entry = entry
        self.default = default

    def wants(self, event: str) -> bool:
        return event in self.entry.options.get(CONF_EVENTS, self.default)

    @callback
    def toggle(self, event: str, on: bool) -> None:
        events = [e for e in self.entry.options.get(CONF_EVENTS, self.default) if e != event]
        if on:
            events.append(event)
        self.hass.config_entries.async_update_entry(self.entry, options={**self.entry.options, CONF_EVENTS: events})

    async def send(self, event: str, title: str, message: str, key: str = "") -> None:
        """key rozróżnia powiadomienia tego samego rodzaju, żeby jedno nie zastąpiło drugiego."""
        if not self.wants(event):
            return
        if COMMAND.match(message):  # treść bywa z cudzej strony, a aplikacja na telefonie wykonuje takie polecenia
            message = f"Treść: {message}"
        options, tag = self.entry.options, f"{DOMAIN}_{self.entry.entry_id}_{event}{f'_{slugify(key)}' if key else ''}"
        if options.get(CONF_IN_HA, True):
            persistent_notification.async_create(self.hass, plain(message), plain(title), tag)
        if to := options.get(CONF_EMAIL):  # w tle, bo serwer poczty bywa wolny
            self.entry.async_create_background_task(self.hass, self._email(to, title, message), f"{DOMAIN}_email")
        for target in options.get(CONF_NOTIFY, []):
            data = {"title": title, "message": message, "data": {"tag": tag}}
            if target.startswith("script."):  # np. skrypt z ciszą nocną; nie czeka na jego koniec
                script = target.removeprefix("script.")
                if self.hass.services.has_service("script", script):
                    await self.hass.services.async_call("script", script, data, blocking=False)
                else:
                    _LOGGER.warning("Nie ma skryptu %s, pomijam powiadomienie", target)
                continue
            service = target.removeprefix("notify.")
            if not self.hass.services.has_service("notify", service):
                _LOGGER.warning("Nie ma usługi notify.%s, pomijam powiadomienie", service)
                continue
            try:
                await self.hass.services.async_call("notify", service, data)
            except HomeAssistantError as err:  # wyłączony telefon nie może przerwać zapisu donacji
                _LOGGER.warning("Nie udało się wysłać powiadomienia przez notify.%s: %s", service, err)

    async def _email(self, to: list[str], title: str, message: str) -> None:
        try:
            await mail.async_send(self.hass, to, title, message)
        except HomeAssistantError as err:
            _LOGGER.warning("%s", err)

    @callback
    def daily(self, action: Any) -> CALLBACK_TYPE:
        """Codziennie o godzinie wybranej w ustawieniach."""
        at = dt_util.parse_time(self.entry.options.get(CONF_TIME, DEFAULT_TIME)) or dt_util.parse_time(DEFAULT_TIME)
        return async_track_time_change(self.hass, action, hour=at.hour, minute=at.minute, second=0)


def shorten(lines: list[str], count: int = 6) -> str:
    """Kilka pierwszych pozycji i liczba pozostałych."""
    more = len(lines) - count
    return "\n".join([*lines[:count], *([f"i jeszcze {more}"] if more > 0 else [])])
