"""Pobieranie raportu PDF i pliku CSV przez podpisany, krótko ważny link."""

from __future__ import annotations

from datetime import timedelta
from http import HTTPStatus
from pathlib import Path
from typing import Any

from aiohttp import web
from homeassistant.components import persistent_notification
from homeassistant.components.http import KEY_HASS, HomeAssistantView, StaticPathConfig
from homeassistant.components.http.auth import async_sign_path
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from . import export, mail
from .const import CONF_EARLIER, CONF_EMAIL, CONF_GROUP, CONF_KIND, DOMAIN, KIND_DONOR, VERSION
from .donor import DonorData

VALID = timedelta(minutes=15)
TYPES = {"pdf": "application/pdf", "csv": "text/csv"}

CARD_URL = f"/{DOMAIN}/raport-card.js"


async def async_register_card(hass: HomeAssistant) -> None:
    """Karta pulpitu „Raport krwiodawcy”; plik jest publiczny, ale nie zawiera żadnych danych."""
    if "frontend" not in hass.config.components:
        return
    from homeassistant.components.frontend import add_extra_js_url

    await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, str(Path(__file__).parent / "www" / "raport-card.js"), True)])
    add_extra_js_url(hass, f"{CARD_URL}?v={VERSION}")


async def async_file(hass: HomeAssistant, donor: DonorData, kind: str) -> tuple[str, bytes]:
    """(nazwa, treść) raportu PDF albo kopii CSV."""
    entry, now = donor.entry, dt_util.now()
    if kind == "pdf":
        options = entry.options
        body = await hass.async_add_executor_job(
            export.report,
            entry.title,
            donor.sex,
            options.get(CONF_GROUP),
            options.get(CONF_EARLIER, 0),
            list(donor.donations),
            now,
        )
    else:
        body = export.to_csv(donor.donations, now.date())
    return f"donacje-{slugify(entry.title)}-{now:%Y-%m-%d}.{kind}", body


async def async_email_report(hass: HomeAssistant, donor: DonorData) -> None:
    """Raport PDF i kopia CSV na adresy z ustawień powiadomień dawcy."""
    if not (to := donor.entry.options.get(CONF_EMAIL)):
        raise ServiceValidationError("Wpisz adres e-mail w powiadomieniach dawcy")
    files = tuple([(*await async_file(hass, donor, kind), TYPES[kind]) for kind in ("pdf", "csv")])
    await mail.async_send(
        hass,
        to,
        f"Raport donacji: {donor.entry.title}",
        f"W załączniku jest raport PDF i kopia CSV historii donacji z dnia {dt_util.now():%d.%m.%Y}.",
        files,
    )


class ExportView(HomeAssistantView):
    """Plik powstaje w chwili pobrania i nigdzie się nie zapisuje."""

    url = "/api/krwiodawca/{entry_id}/donacje.{kind}"
    name = "api:krwiodawca:export"

    async def get(self, request: web.Request, entry_id: str, kind: str) -> web.Response:
        hass = request.app[KEY_HASS]
        entry = hass.config_entries.async_get_entry(entry_id)
        if (
            entry is None
            or entry.domain != DOMAIN
            or entry.data[CONF_KIND] != KIND_DONOR
            or entry.state is not ConfigEntryState.LOADED
            or kind not in TYPES
        ):
            return web.Response(status=HTTPStatus.NOT_FOUND)
        name, body = await async_file(hass, entry.runtime_data, kind)
        return web.Response(
            body=body,
            content_type=TYPES[kind],
            headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )


def link(hass: HomeAssistant, entry_id: str, kind: str) -> str:
    """Link ważny 15 minut."""
    return async_sign_path(hass, f"/api/krwiodawca/{entry_id}/donacje.{kind}", VALID, use_content_user=True)


@callback
def offer(hass: HomeAssistant, donor: DonorData) -> None:
    """Powiadomienie z linkami; znika razem z ich ważnością."""
    entry = donor.entry
    tag = f"{DOMAIN}_{entry.entry_id}_export"
    persistent_notification.async_create(
        hass,
        f"[Pobierz raport PDF]({link(hass, entry.entry_id, 'pdf')})\n\n"
        f"[Pobierz plik CSV]({link(hass, entry.entry_id, 'csv')})\n\nLinki działają 15 minut.",
        f"{entry.title}: historia donacji",
        tag,
    )
    if donor.export_timer:  # starszy zegar nie może skasować nowszego powiadomienia
        donor.export_timer()

    @callback
    def expired(_: Any) -> None:
        donor.export_timer = None
        persistent_notification.async_dismiss(hass, tag)

    donor.export_timer = async_call_later(hass, VALID, expired)
