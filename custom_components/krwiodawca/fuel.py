"""Zniżki na paliwo dla dawców: odczyt tabel z krwiodawcy.org i dopasowanie do statusu dawcy."""

from __future__ import annotations

import re
from typing import Any

from bs4 import BeautifulSoup, Tag

from .parsers import text

URL_FUEL = "https://krwiodawcy.org/rabaty-dla-honorowych-dawcow-krwi-na-stacjach-benzynowych"
URL_APPLY = "https://shdkrydultowy.eu/o-nas/nasze-osiagniecia/rabaty-paliwowe-dla-hdk"
HDK, ZHDK_32, ZHDK_1, NATION = "HDK", "ZHDK III/II stopnia", "ZHDK I stopnia", "Zasłużony dla Zdrowia Narodu"
STATUSES = [HDK, ZHDK_32, ZHDK_1, NATION]


def _mol(evo: int, lpg: int, plus: int, wash: int) -> dict[str, str]:
    return {
        "ON Evo": f"{evo} gr/l",
        "Pb95 Evo": f"{evo} gr/l",
        "LPG": f"{lpg} gr/l",
        "ON Evo Plus": f"{plus} gr/l",
        "Pb98 Evo Plus": f"{plus} gr/l",
        "Myjnia": f"{wash}%",
    }


# Ostatnie znane stawki, używane do pierwszego udanego odczytu
KNOWN: dict[str, Any] = {
    "updated": "2026-11-05",
    "orlen": {
        "EFECTA 95": "8 gr/l",
        "EFECTA DIESEL": "8 gr/l",
        "LPG": "8 gr/l",
        "VERVA 98": "12 gr/l",
        "VERVA ON": "12 gr/l",
        "Myjnia automatyczna": "10%",
        "Odkurzacz samoobsługowy": "10%",
    },
    "mol": {
        HDK: _mol(8, 5, 12, 15),
        ZHDK_32: _mol(10, 8, 16, 15),
        ZHDK_1: _mol(12, 10, 20, 15),
        NATION: _mol(15, 12, 25, 20),
    },
}


def _rate(value: str) -> str | None:
    """„0,08 zł/ litr” i „8 gr. / litr” -> „8 gr/l”, „10,0%” -> „10%”."""
    if not (match := re.search(r"(\d+(?:[.,]\d+)?)\s*(zł|gr|%)", value.casefold())):
        return None
    number = float(match[1].replace(",", "."))
    if match[2] == "%":
        return f"{number:g}%"
    return f"{round(number * 100 if match[2] == 'zł' else number, 1):g} gr/l"


def _status(header: str) -> str | None:
    low = header.casefold()
    if "zdrowia narodu" in low:
        return NATION
    if re.search(r"\biii\b", low):
        return ZHDK_32
    if re.search(r"\bi\b\s*stopnia", low):
        return ZHDK_1
    return HDK if "honorow" in low or "hdk" in low else None


def _before(table: Tag) -> str:
    """Tekst między poprzednią tabelą a tą."""
    parts: list[str] = []
    for node in table.find_all_previous(string=True):
        if node.find_parent("table"):
            break
        if node.strip() and node.parent.name not in ("script", "style"):
            parts.append(node.strip())
        if sum(map(len, parts)) > 250:
            break
    return " ".join(reversed(parts))


def parse_fuel(html: str) -> dict[str, Any] | None:
    """Zwraca stawki albo None, gdy układ strony się zmienił."""
    soup = BeautifulSoup(html, "html.parser")
    orlen: dict[str, str] = {}
    mol: list[tuple[str | None, dict[str, str]]] = []
    for table in soup.find_all("table"):
        if table.find("table"):
            continue
        rates, header = {}, []
        for tr in table.find_all("tr"):
            cells = [text(c) for c in tr.find_all(["td", "th"])]
            if len(cells) >= 2 and (rate := _rate(cells[1])):
                rates[cells[0].strip(" :")] = rate
            else:
                header += cells
        names = " ".join(rates).casefold()
        if "efecta" in names or "verva" in names:
            orlen |= rates
        elif re.search(r"\bevo\b", names):
            mol.append((_status(" ".join(header)) or _status(_before(table)), rates))
    found = dict(mol)
    if set(found) != set(STATUSES):  # nagłówki nieczytelne: na stronie tabele idą od najniższego statusu
        if len(mol) != len(STATUSES):
            return None
        found = {status: rates for status, (_, rates) in zip(STATUSES, mol, strict=True)}
    if not orlen:
        return None
    meta = soup.find("meta", property="article:modified_time")
    return {
        "updated": str(meta["content"])[:10] if meta and meta.get("content") else None,
        "orlen": orlen,
        "mol": {status: found[status] for status in STATUSES},
    }


def status_for(title: str) -> str:
    """Tytuł dawcy -> status w cenniku MOL."""
    return {
        "ZHDK III stopnia": ZHDK_32,
        "ZHDK II stopnia": ZHDK_32,
        "ZHDK I stopnia": ZHDK_1,
        NATION: NATION,
    }.get(title, HDK)


def best(rates: dict[str, str]) -> str:
    """Najwyższa zniżka na litrze."""
    values = [float(r.split()[0]) for r in rates.values() if r.endswith("gr/l")]
    return f"{max(values):g} gr/l" if values else "brak"
