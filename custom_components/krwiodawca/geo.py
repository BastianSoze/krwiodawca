"""Odległości i wyszukiwanie miejscowości (baza GeoNames, CC BY 4.0)."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from math import asin, cos, radians, sin, sqrt
from pathlib import Path

from .const import CENTRES, NEAREST_CENTRES

MAX_FROM_CENTRE = 150
Place = tuple[float, float, str]


def distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Odległość w linii prostej, w km."""
    a, b, c, d = map(radians, (lat1, lon1, lat2, lon2))
    return 12742 * asin(sqrt(sin((c - a) / 2) ** 2 + cos(a) * cos(c) * sin((d - b) / 2) ** 2))


@lru_cache(maxsize=1)
def places() -> dict[str, list[tuple[float, float, str, int]]]:
    """Baza miejscowości; czyta plik, więc pierwszy raz wołać poza pętlą zdarzeń."""
    raw = json.loads(Path(__file__).with_name("miejscowosci.json").read_text(encoding="utf-8"))
    result: dict[str, list[tuple[float, float, str, int]]] = {}
    for name, lat, lon, voivodeship, people in raw:
        result.setdefault(name.casefold(), []).append((lat, lon, voivodeship, people))
    return result


def clean_town(name: str) -> str:
    """„Ostrów Wlkp.” -> „Ostrów Wielkopolski”, „Stanin (Kosuty)” -> „Stanin”."""
    name = re.sub(r"\(.*?\)", "", name)
    for short, full in (("Wlkp.", "Wielkopolski"), ("Maz.", "Mazowiecki"), ("Śl.", "Śląski")):
        name = name.replace(short, full)
    return re.sub(r"\s+", " ", name).strip(" ,.-")


def find(name: str, centre: str) -> Place | None:
    """Miejscowość o tej nazwie w zasięgu centrum: najpierw to samo województwo, potem najbliższa."""
    if not name or centre not in CENTRES:
        return None
    voivodeship, lat, lon, _ = CENTRES[centre]
    found = [
        (p[2] != voivodeship, distance(lat, lon, p[0], p[1]), p)
        for p in places().get(clean_town(name).casefold(), [])
    ]
    found = [f for f in found if not f[0] or f[1] <= MAX_FROM_CENTRE]
    if not found:
        return None
    best = min(found, key=lambda f: (f[0], f[1]))[2]
    return best[0], best[1], best[2]


def town_from_text(centre: str, *texts: str) -> str | None:
    """Miejscowość z adresu, gdy źródło zostawiło pustą kolumnę."""
    for text in texts:
        if match := re.search(r"\d\d-\d{3}\s+([^,\d]+)", text):
            if find(match[1], centre):
                return clean_town(match[1])
    for text in texts:
        for part in re.split(r"[,–]| - ", text):
            if find(part, centre):
                return clean_town(part)
    for text in texts:  # „Zespół Szkół Budowlanych Radom”, ale nie „ul. Radomska” ani „ul. Warszawa”
        words = re.sub(r"\b(ul|al|pl|os)\.\s*\S+", " ", text, flags=re.I).replace(",", " ").split()
        for size in (2, 1):
            for i in range(len(words) - size, -1, -1):
                part = " ".join(words[i : i + size])
                if part[:1].isupper() and find(part, centre):
                    return clean_town(part)
    return None


def voivodeship_at(lat: float, lon: float) -> str:
    """Województwo najbliższej znanej miejscowości."""
    return min(
        (distance(lat, lon, p[0], p[1]), p[2]) for group in places().values() for p in group
    )[1]


def nearest_centres(lat: float, lon: float, count: int = NEAREST_CENTRES) -> list[tuple[str, float]]:
    """Najbliższe centra regionalne z odległością w km (bez MSWiA, które ma ten sam adres co Warszawa)."""
    found = sorted((distance(lat, lon, c[1], c[2]), name) for name, c in CENTRES.items() if name != "Centrum MSWiA")
    return [(name, round(km)) for km, name in found[:count]]
