"""Wysyłka e-maili z własnej skrzynki użytkownika (SMTP)."""

from __future__ import annotations

import ipaddress
import logging
import smtplib
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util.ssl import get_default_context

from .const import CONF_KIND, DOMAIN, KIND_MAIL
from .web import resolve

_LOGGER = logging.getLogger(__name__)
TIMEOUT = 30
SSL, STARTTLS, PLAIN = SECURITY = ["ssl", "starttls", "none"]
# Popularne skrzynki: domeny -> serwer; w każdej port 465 i SSL
SERVERS: dict[str, tuple[str, ...]] = {
    "smtp.gmail.com": ("gmail.com", "googlemail.com"),
    "smtp.wp.pl": ("wp.pl",),
    "poczta.o2.pl": ("o2.pl", "tlen.pl", "go2.pl"),
    "smtp.poczta.onet.pl": ("onet.pl", "poczta.onet.pl", "op.pl", "vp.pl", "onet.eu", "poczta.onet.eu"),
    "poczta.interia.pl": ("interia.pl", "interia.eu", "interia.com", "poczta.fm", "intmail.pl", "interiowy.pl"),
}
Attachment = tuple[str, bytes, str]  # nazwa, treść, typ MIME


def server_for(address: str) -> str | None:
    """Serwer znanej skrzynki po domenie adresu."""
    domain = address.rpartition("@")[2].casefold()
    return next((host for host, domains in SERVERS.items() if domain in domains), None)



class UnencryptedError(ValueError):
    """Hasło i historia donacji poszłyby przez internet otwartym tekstem."""


def _only_home(host: str, port: int) -> None:
    """Bez szyfrowania wolno łączyć się tylko z serwerem w sieci domowej."""
    if any(ipaddress.ip_address(a).is_global for a in resolve(host, port)):
        raise UnencryptedError(host)


def send(
    account: dict[str, Any], to: list[str], subject: str, text: str, attachments: tuple[Attachment, ...] = ()
) -> None:
    """Wysyła jedną wiadomość; każdy odbiorca dostaje ją osobno, więc nie widzi pozostałych."""
    if account["security"] == PLAIN:
        _only_home(account["host"], int(account["port"]))
    client_class = smtplib.SMTP_SSL if account["security"] == SSL else smtplib.SMTP
    extra = {"context": get_default_context()} if account["security"] == SSL else {}
    with client_class(account["host"], int(account["port"]), timeout=TIMEOUT, **extra) as client:
        if account["security"] == STARTTLS:
            client.starttls(context=get_default_context())
        if account.get("password"):
            client.login(account.get("username") or account["email"], account["password"])
        for address in to:
            message = EmailMessage()
            message["Subject"] = " ".join(subject.split())
            message["From"] = f"Krwiodawca <{account['email']}>"
            message["To"] = address
            message["Date"] = formatdate(localtime=True)
            message["Message-ID"] = make_msgid(domain=account["email"].rpartition("@")[2])
            message["Auto-Submitted"] = "auto-generated"
            message.set_content(f"{text}\n\n-- \nKrwiodawca, Home Assistant\n")
            for name, body, mime in attachments:
                kind, _, subtype = mime.partition("/")
                message.add_attachment(body, maintype=kind, subtype=subtype, filename=name)
            client.send_message(message)


def account(hass: HomeAssistant) -> ConfigEntry | None:
    """Wpis z kontem e-mail, jeśli użytkownik je dodał."""
    return next((e for e in hass.config_entries.async_entries(DOMAIN) if e.data[CONF_KIND] == KIND_MAIL), None)


async def async_send(
    hass: HomeAssistant, to: list[str], subject: str, text: str, attachments: tuple[Attachment, ...] = ()
) -> None:
    """Wysyła z dodanego konta; problem zgłasza jako HomeAssistantError, bez hasła w treści."""
    if not (entry := account(hass)):
        raise HomeAssistantError("Najpierw dodaj konto e-mail: Dodaj integrację, Krwiodawca, Konto e-mail")
    try:
        await hass.async_add_executor_job(send, dict(entry.data), to, subject, text, attachments)
    except smtplib.SMTPAuthenticationError as err:
        raise HomeAssistantError("Skrzynka odrzuciła login lub hasło. Popraw je we wpisie „Konto e-mail”") from err
    except UnencryptedError as err:
        raise HomeAssistantError("Wysyłka bez szyfrowania działa tylko z serwerem w sieci domowej. Wybierz SSL/TLS albo STARTTLS") from err
    except (OSError, smtplib.SMTPException, ValueError) as err:
        raise HomeAssistantError(f"Nie udało się wysłać e-maila: {type(err).__name__}") from err
