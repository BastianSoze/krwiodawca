"""Odczyt stron z zapasami i akcjami. Czyste funkcje, bez Home Assistant."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import date, datetime
from html import unescape
from typing import Any

from bs4 import BeautifulSoup, Tag

from . import geo
from .const import (
    CENTRES,
    CRITICAL,
    GROUPS,
    HIGH,
    LOW,
    MEDIUM,
    PLASMA_ONLY,
    STOPPED,
    SUFFICIENT,
    UNKNOWN,
    URL_LUBLIN_NOW,
    URL_LUBLIN_YEAR,
)
from .web import safe

FILES = {
    "critical": CRITICAL,
    "low": LOW,
    "medium": MEDIUM,
    "sufficient": SUFFICIENT,
    "high": HIGH,
    "stopped": STOPPED,
    "plasma": PLASMA_ONLY,
    "unknown": UNKNOWN,
}
WORDS = [
    (r"wstrzym", STOPPED),
    (r"tylko osocze", PLASMA_ONLY),
    (r"bardzo nisk|piln|krytycz", CRITICAL),
    (r"nisk|potrzeb", LOW),
    (r"średni", MEDIUM),
    (r"optymaln|wystarcz|zadowal", SUFFICIENT),
    (r"wysok|dużo|\bpełn|zapas", HIGH),
]


def text(node: Tag | None) -> str:
    return re.sub(r"\s+", " ", node.get_text(" ")).strip() if node else ""


@dataclass
class CentreStock:
    """Zapasy jednego centrum."""

    levels: dict[str, str] = field(default_factory=dict)
    labels: dict[str, str] = field(default_factory=dict)
    platelets: dict[str, str] = field(default_factory=dict)
    message: str = ""
    read: datetime | None = None


@dataclass
class Drive:
    """Jedna akcja poboru krwi."""

    day: date
    centre: str
    town: str
    place: str
    hours: str
    kind: str
    notes: str = ""
    closed: bool = False
    url: str = ""
    signup: str = ""
    lat: float | None = None
    lon: float | None = None
    voivodeship: str | None = None
    distance: float | None = None

    @property
    def key(self) -> str:
        """Krótki, trwały identyfikator zaczynający się od daty."""
        raw = f"{self.centre}|{self.town}|{self.place}|{self.hours}".casefold()
        return f"{self.day:%Y%m%d}{hashlib.md5(raw.encode(), usedforsecurity=False).hexdigest()[:10]}"


def level(file: str, label: str) -> str:
    """Poziom z nazwy obrazka; centra rysujące własne krople rozpoznaje po opisie lub procentach."""
    if (stem := file.split("?")[0].rsplit("/", 1)[-1].removesuffix(".svg")) in FILES:
        return FILES[stem]
    low = label.casefold()
    for pattern, result in WORDS:
        if re.search(pattern, low):
            return result
    if match := re.search(r"(\d+(?:[.,]\d+)?)\s*%", low):
        value = float(match[1].replace(",", "."))
        for top, result in ((15, CRITICAL), (30, LOW), (60, MEDIUM), (90, SUFFICIENT)):
            if value < top:
                return result
        return HIGH
    return UNKNOWN


def parse_stock(html: str) -> dict[str, CentreStock]:
    """Strona krew.info/zapasy."""
    result: dict[str, CentreStock] = {}
    for section in BeautifulSoup(html, "html.parser").select("section.centre"):
        city = section.get("data-city") or text(section.find("h2"))
        stock = CentreStock()
        target, after_platelets = stock.levels, False
        for node in section.find_all(["h3", "figure", "div", "p"]):
            if node.name == "h3":
                after_platelets = "płytk" in text(node).casefold()
            elif node.name == "div" and "warning" in (node.get("class") or []):
                stock.message = text(node).removeprefix("Komunikat centrum:").strip()
            elif node.name == "p" and "meta" in (node.get("class") or []):
                if dates := re.findall(r"(\d\d\.\d\d\.\d{4} \d\d:\d\d)", text(node)):
                    stock.read = max(datetime.strptime(d, "%d.%m.%Y %H:%M") for d in dates)
            elif node.name == "figure":
                group = text(node.find("strong")).replace("−", "-").replace("–", "-").upper().replace("O", "0")
                if group not in GROUPS:
                    continue
                label = text(node.select_one("figcaption span"))
                image = node.find("img")
                target = stock.platelets if after_platelets else stock.levels
                target[group] = level(image.get("src", "") if image else "", label)
                if not after_platelets:
                    stock.labels[group] = label
        if stock.levels:
            result[city] = stock
    return result


ROW = re.compile(r'<tr\b[^>]*?\bdata-centre="([^"]*)"[^>]*>.*?</tr>', re.S)


def parse_drives(html: str, centres: Collection[str] | None = None) -> list[Drive]:
    """Zbiorczy harmonogram krwiodawcy.org; czyta tylko wiersze wskazanych centrów, bo strona ma ponad 1 MB."""
    rows = [(unescape(m[1]), m[0]) for m in ROW.finditer(html)]
    if not rows:
        raise ValueError("układ strony z akcjami się zmienił")
    html = f"<table>{''.join(row for centre, row in rows if centres is None or centre in centres)}</table>"
    result = []
    for row in BeautifulSoup(html, "html.parser").select("tr[data-date]"):
        cells = {c.get("data-col"): c for c in row.find_all("td")}
        get = {k: text(v) for k, v in cells.items()}
        try:
            day = date.fromisoformat(row["data-date"])
        except ValueError:
            continue
        centre = row.get("data-centre") or get.get("centre", "")
        place, address = get.get("place", ""), get.get("address", "")
        town = get.get("town") or geo.town_from_text(centre, address, place) or ""
        everything = " ".join(get.values()).casefold()
        links = {k: (cells[k].find("a") if k in cells else None) for k in ("signup", "map")}
        result.append(
            Drive(
                day=day,
                centre=centre,
                town=town,
                place=", ".join(dict.fromkeys(p for p in (place, address) if p)),
                hours=get.get("hours", ""),
                kind=get.get("type", ""),
                notes=get.get("notes", ""),
                closed=bool(re.search(r"zamknięt|tylko dla pracownik", everything)),
                url=safe(links["map"]["href"]) if links["map"] else "",
                signup=safe(links["signup"]["href"]) if links["signup"] else "",
            )
        )
    return result


def grid(table: Tag) -> list[list[str]]:
    """Tabela z rozwiniętymi scaleniami komórek."""
    rows: list[list[str]] = []
    carry: dict[int, tuple[int, str]] = {}
    for tr in table.find_all("tr"):
        row: list[str] = []
        cells = iter(tr.find_all(["td", "th"]))
        while True:
            col = len(row)
            if col in carry:
                left, value = carry.pop(col)
                row.append(value)
                if left > 1:
                    carry[col] = (left - 1, value)
                continue
            if (cell := next(cells, None)) is None:
                break
            value = text(cell)
            span = int(cell.get("rowspan") or 1)
            for _ in range(int(cell.get("colspan") or 1)):
                if span > 1:
                    carry[len(row)] = (span - 1, value)
                row.append(value)
        rows.append(row)
    return rows


def parse_lublin_year(html: str) -> list[Drive]:
    """Roczny harmonogram stałych akcji RCKiK Lublin."""
    tables = BeautifulSoup(html, "html.parser").find_all("table")
    if not tables:
        raise ValueError("brak tabeli z planem rocznym")
    rows = grid(max(tables, key=lambda t: len(t.find_all("tr"))))
    year = next((int(m[1]) for r in rows[:3] for c in r if (m := re.search(r"\b(20\d\d)\b", c))), None)
    if year is None:
        raise ValueError("brak roku w planie rocznym")
    result = []
    for row in rows:
        if len(row) < 7 or not row[0].isdigit():
            continue
        _, town, place, kind, days, _, hours = row[:7]
        for day, month in re.findall(r"(\d{1,2})\.(\d{1,2})", days):
            try:
                when = date(year, int(month), int(day))
            except ValueError:
                continue
            result.append(Drive(when, "Lublin", town, place, hours, _lublin_kind(kind), url=URL_LUBLIN_YEAR))
    return result


def _lublin_kind(value: str) -> str:
    return "Mobilna" if re.search("ambulans|autobus", value.casefold()) else "Stacjonarna"


def parse_lublin_now(html: str) -> list[Drive]:
    """Bieżące akcje terenowe RCKiK Lublin (kolumny rozpoznawane po nagłówkach)."""
    result = []
    for table in BeautifulSoup(html, "html.parser").find_all("table"):
        rows = table.find_all("tr")
        head = [text(c).casefold() for c in rows[0].find_all(["th", "td"])] if rows else []
        if not any("data akcji" in h for h in head):
            continue
        for tr in rows[1:]:
            cells = tr.find_all("td")
            if len(cells) != len(head):
                continue
            get: dict[str, Any] = {h: text(c) for h, c in zip(head, cells, strict=True)}
            if iso := re.search(r"(\d{4})-(\d\d)-(\d\d)", get["data akcji"]):
                parts = iso[1], iso[2], iso[3]
            elif pl := re.search(r"(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{4})", get["data akcji"]):
                parts = pl[3], pl[2], pl[1]
            else:
                continue
            try:
                when = date(*map(int, parts))
            except ValueError:
                continue
            place = ", ".join(p for p in (get.get("lokalizacja", ""), get.get("ulica", "")) if p)
            hours = get.get("godziny rejestracji", "")
            result.append(
                Drive(when, "Lublin", get.get("miejscowość", ""), place, hours, _lublin_kind(str(cells[0])), url=URL_LUBLIN_NOW)
            )
    return result


def merge_lublin(now: list[Drive], year: list[Drive]) -> list[Drive]:
    """Bieżąca lista jest ważniejsza niż roczny plan dla tej samej miejscowości i dnia."""
    known = {(d.day, d.town.casefold()) for d in now}
    return [*now, *(d for d in year if (d.day, d.town.casefold()) not in known)]


def locate(drives: list[Drive], cache: dict[str, Any]) -> list[tuple[str, str]]:
    """Dopisuje współrzędne; zwraca miejscowości, których nie ma w bazie ani w pamięci."""
    missing: dict[tuple[str, str], None] = {}
    for drive in drives:
        if not drive.town:
            drive.voivodeship = CENTRES[drive.centre][0] if drive.centre in CENTRES else None
            continue
        found = geo.find(drive.town, drive.centre)
        key = f"{drive.centre}|{geo.clean_town(drive.town)}"
        if not found and key in cache:
            found = tuple(cache[key]) if cache[key] else None
        elif not found and drive.centre in CENTRES:
            missing[(drive.centre, geo.clean_town(drive.town))] = None
        if found:
            drive.lat, drive.lon, drive.voivodeship = found
        elif drive.centre in CENTRES:
            drive.voivodeship = CENTRES[drive.centre][0]
    return list(missing)
