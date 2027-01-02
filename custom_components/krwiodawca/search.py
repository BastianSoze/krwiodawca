"""Wyszukiwanie miejscowości z gminą, powiatem i województwem (OpenStreetMap)."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .const import URL_GEOCODE, VOIVODESHIPS
from .web import async_get_json

KINDS = ("city", "town", "village", "hamlet", "isolated_dwelling", "suburb")


def parse_places(hits: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    """Wyniki wyszukiwania bez powtórzeń; dokładna nazwa ma pierwszeństwo przed podobnymi."""
    found: dict[tuple[str, str, str], dict[str, Any]] = {}
    for hit in hits:
        address = hit.get("address", {})
        voivodeship = address.get("state", "").removeprefix("województwo ").strip().casefold()
        if voivodeship not in VOIVODESHIPS:
            continue
        name = hit.get("name") or next((address[k] for k in KINDS if k in address), "")
        if not name:
            continue
        gmina = address.get("municipality", "").removeprefix("gmina ").strip()
        powiat = address.get("county", "").removeprefix("powiat ").strip()
        if not powiat:  # Lublin, Warszawa itd. same są powiatem
            powiat = f"{address.get('city') or name} (miasto na prawach powiatu)"
        found.setdefault(
            (name, gmina, powiat),
            {
                "town": name,
                "gmina": gmina,
                "powiat": powiat,
                "voivodeship": voivodeship,
                "latitude": float(hit["lat"]),
                "longitude": float(hit["lon"]),
            },
        )
    places = list(found.values())
    wanted = query.split(",")[0].strip().casefold()
    return [p for p in places if p["town"].casefold() == wanted] or places


def label(place: dict[str, Any]) -> str:
    """Opis na liście wyboru."""
    parts = [place["town"]]
    if place["gmina"]:
        parts.append(f"gm. {place['gmina']}")
    parts += [f"pow. {place['powiat']}", f"woj. {place['voivodeship']}"]
    return ", ".join(parts)


async def async_search(hass: HomeAssistant, query: str) -> list[dict[str, Any]]:
    """Szuka miejscowości w Polsce po nazwie."""
    params = {
        "q": query,
        "format": "jsonv2",
        "addressdetails": "1",
        "countrycodes": "pl",
        "featureType": "settlement",
        "accept-language": "pl",
        "limit": "20",
    }
    return parse_places(await async_get_json(hass, URL_GEOCODE, params), query)
