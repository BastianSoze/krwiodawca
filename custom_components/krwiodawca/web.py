"""Wspólne pobieranie stron."""

from __future__ import annotations

import asyncio
import codecs
import ipaddress
import json
import re
import socket
from typing import Any
from urllib.parse import urlencode, urljoin, urlsplit

from aiohttp import ClientError, ClientTimeout
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import USER_AGENT

MAX_BYTES = 8_000_000  # największa strona (harmonogram akcji) ma ponad 1 MB
MAX_REDIRECTS = 5
MAX_DEPTH = 1000  # zwykłe strony mają kilkanaście poziomów
NESTED = re.compile(r"<(/?)(?:div|section|article|main|table|tbody|tr|td|ul|ol|li|p|span|font|a|b|i|em|strong|blockquote)\b", re.I)
LOCAL = (".local", ".lan", ".internal", ".home", ".localhost", ".home.arpa", ".ts.net")


def public(url: str) -> bool:
    """Czy to adres zwykłej strony w internecie, a nie urządzenia w sieci domowej. Część adresów pochodzi z cudzych stron."""
    try:
        parts = urlsplit(url.strip())
        host = (parts.hostname or "").rstrip(".").casefold()
        port = parts.port
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or port not in (None, 80, 443) or "@" in parts.netloc:
        return False
    try:
        ipaddress.ip_address(host)
    except ValueError:
        # nazwa musi mieć domenę z literami; odpadają też zapisy adresu IP w rodzaju 127.1 i 0x7f.1
        return "." in host and not host.endswith(LOCAL) and not host.rpartition(".")[2][:1].isdigit()
    return False


def safe(url: str | None) -> str:
    """Link z cudzej strony do pokazania użytkownikowi; inny niż http i https znika."""
    url = (url or "").strip()
    return url if url.casefold().startswith(("http://", "https://")) else ""


def too_deep(html: str) -> bool:
    """Spreparowana strona z tysiącami zagnieżdżonych elementów na długo zajęłaby procesor."""
    depth = 0
    for match in NESTED.finditer(html):
        depth = max(depth - 1, 0) if match[1] else depth + 1
        if depth > MAX_DEPTH:
            return True
    return False


def resolve(host: str, port: int) -> list[str]:
    """Adresy IP nazwy; błąd DNS to OSError."""
    return [str(info[4][0]).partition("%")[0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]


def in_internet(host: str, port: int) -> bool:
    """Zwykła nazwa domeny też może wskazywać na urządzenie w sieci domowej."""
    addresses = resolve(host, port)
    return bool(addresses) and all(ipaddress.ip_address(a).is_global for a in addresses)


async def _check(hass: HomeAssistant, url: str) -> None:
    if not public(url):
        raise ClientError("niedozwolony adres strony")
    parts = urlsplit(url.strip())
    port = parts.port or (443 if parts.scheme == "https" else 80)
    try:
        async with asyncio.timeout(20):
            allowed = await hass.async_add_executor_job(in_internet, parts.hostname, port)
    except (OSError, UnicodeError) as err:
        if isinstance(err, TimeoutError):
            raise
        raise ClientError("nie ma takiej strony w DNS") from err
    if not allowed:
        raise ClientError("niedozwolony adres strony")


def decode(body: bytes, charset: str | None) -> str:
    """Nieznane kodowanie podane przez stronę nie może przerwać odświeżania."""
    try:
        codecs.lookup(charset or "utf-8")
        return body.decode(charset or "utf-8", "replace")
    except (LookupError, ValueError):
        return body.decode("utf-8", "replace")


async def async_get_json(hass: HomeAssistant, url: str, params: dict[str, str]) -> Any:
    """Odpowiedź JSON z tymi samymi ograniczeniami co strony."""
    try:
        return json.loads(await async_get_text(hass, f"{url}?{urlencode(params)}"))
    except RecursionError as err:
        raise ClientError("nietypowa odpowiedź") from err


async def async_get_text(hass: HomeAssistant, url: str) -> str:
    """Treść strony; błędy sieci, statusy 4xx/5xx i niedozwolone adresy zgłasza jako ClientError albo TimeoutError."""
    session = async_get_clientsession(hass)
    for _ in range(MAX_REDIRECTS + 1):
        await _check(hass, url)
        async with session.get(
            url, headers={"User-Agent": USER_AGENT}, timeout=ClientTimeout(total=60), allow_redirects=False
        ) as response:
            if response.status in (301, 302, 303, 307, 308) and (target := response.headers.get("Location")):
                url = urljoin(url, target)  # każde przekierowanie przechodzi tę samą kontrolę
                continue
            response.raise_for_status()
            body = bytearray()
            async for chunk in response.content.iter_chunked(65536):
                body += chunk
                if len(body) > MAX_BYTES:
                    raise ClientError("strona jest za duża")
            html = decode(bytes(body), response.charset)
            if await hass.async_add_executor_job(too_deep, html):
                raise ClientError("nietypowa budowa strony")
            return html
    raise ClientError("za dużo przekierowań")
