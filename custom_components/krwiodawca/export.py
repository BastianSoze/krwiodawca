"""Raport PDF oraz eksport i import historii donacji (CSV)."""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterator
from datetime import date, datetime
from pathlib import Path
from typing import Any

from . import rules
from .const import COMBO, KINDS, TYPE_PL, TYPES, WHOLE
from .pdf import MARGIN, WIDTH, Document
from .rules import Donation

COLUMNS = ["data", "rodzaj", "ilość_ml", "osocze_ml", "dawki", "miejsce"]
MAX_ROWS = 2000


def _pl(value: float, digits: int = 2) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def _amount(donation: Donation) -> str:
    return f"{donation.ml} + {donation.plasma_ml} ml" if donation.kind == COMBO else f"{donation.ml} ml"


def _money(value: float) -> str:
    return f"{_pl(value)} zł"


def report(name: str, sex: str, group: str | None, earlier: float, donations: list[Donation], now: datetime) -> bytes:
    """PDF: podsumowanie, lata z ulgą i pełna lista donacji od najstarszej."""
    today = now.date()
    past = rules.done(donations, today)
    litres = round(earlier + sum(map(rules.badge_ml, past)) / 1000, 3)
    badge = rules.badge(sex, litres)
    doc = Document(f"Historia donacji: {name}")
    doc.paragraph("Historia donacji krwi", 20, True, gap=2)
    about = f"{name}, grupa krwi {group}" if group else name
    doc.paragraph(f"{about}. Stan na {now:%d.%m.%Y}, godz. {now:%H:%M}.", 10, grey=0.35, gap=12)

    doc.paragraph("Podsumowanie", 13, True, gap=2)
    rows = [["Liczba donacji", str(len(past))], ["Oddano łącznie", f"{_pl(sum(d.total for d in past) / 1000, 3)} l"]]
    for kind in TYPES:
        if amount := sum(d.parts.get(kind, 0) for d in past):
            rows.append([f"w tym {TYPE_PL[kind]}", f"{amount} ml"])
    if past:
        rows.append(["Pierwsza i ostatnia donacja", f"{past[0].day:%d.%m.%Y} – {past[-1].day:%d.%m.%Y}"])
    if earlier:
        rows.append(["Oddano wcześniej (suma wpisana ręcznie)", f"{_pl(earlier)} l"])
    rows.append(["Do odznaki, w przeliczeniu na krew pełną", f"{_pl(litres, 3)} l"])
    rows.append(["Tytuł", badge["title"]])
    if badge["next"]:
        rows.append([f"Do progu {badge['next']} ({badge['threshold']} l) brakuje", f"{_pl(badge['missing'], 3)} l"])
    full = WIDTH - 2 * MARGIN
    doc.table([("", full * 0.62, False), ("", full * 0.38, True)], rows)

    if past:
        doc.paragraph("Według lat", 13, True, gap=2)
        years = []
        for year in sorted({d.day.year for d in past}):
            tax = rules.tax(donations, year, today)
            count = sum(1 for d in past if d.day.year == year)
            years.append([str(year), str(count), f"{_pl(tax['litres'], 3)} l", f"{tax['rate']} zł", _money(tax["amount"])])
        doc.table(
            [("Rok", 70, False), ("Donacje", 80, True), ("Ilość", 105, True), ("Stawka za litr", 120, True), ("Odliczenie", full - 375, True)],
            years,
        )
        doc.paragraph("Lista donacji", 13, True, gap=2)
        doc.table(
            [("Lp.", 32, False), ("Data", 76, False), ("Rodzaj", 108, False), ("Ilość", 92, True), ("Miejsce", full - 308, False)],
            [[str(i), f"{d.day:%d.%m.%Y}", TYPE_PL[d.kind], _amount(d), d.place or "–"] for i, d in enumerate(past, 1)],
        )
    doc.paragraph(
        "To prywatne zestawienie z danych wpisanych w Home Assistant. Nie zastępuje zaświadczenia z centrum "
        "krwiodawstwa, które jest potrzebne do ulgi podatkowej, odznaki i zwolnienia z pracy. "
        "Odliczenie nie może przekroczyć 6% dochodu, razem z innymi darowiznami.",
        8.5,
        grey=0.35,
    )
    return doc.render()


def to_csv(donations: list[Donation], today: date) -> bytes:
    """Plik do arkusza i do ponownego wczytania. Średnik i BOM, żeby polski Excel otworzył go poprawnie."""
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";", lineterminator="\r\n")
    writer.writerow(COLUMNS)
    for d in rules.done(donations, today):
        place = f"'{d.place}" if d.place[:1] in ("=", "+", "-", "@") else d.place  # arkusz nie uruchomi tego jako formuły
        writer.writerow([d.day.isoformat(), TYPE_PL[d.kind], d.ml, d.plasma_ml or "", f"{d.doses:g}".replace(".", ","), place])
    return out.getvalue().encode("utf-8-sig")


def _kind(value: str) -> str:
    low = value.strip().casefold()
    for kind in KINDS:
        if low in (kind, TYPE_PL[kind]):
            return kind
    if "płytk" in low and "osocz" in low:
        return COMBO
    for kind, word in ((WHOLE, "krew"), ("plasma", "osocz"), ("platelets", "płytk")):
        if word in low:
            return kind
    raise ValueError(f"nieznany rodzaj „{value}”")


def _day(value: str) -> date:
    if match := re.fullmatch(r"(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{4})", value.strip()):
        return date(int(match[3]), int(match[2]), int(match[1]))
    return date.fromisoformat(value.strip())


def _int(value: str) -> int:
    return round(float(re.sub(r"[^\d,.]", "", value).replace(",", ".") or 0))


def _rows(reader: csv.DictReader) -> Iterator[dict[str, Any]]:
    try:
        yield from reader
    except csv.Error as err:
        raise ValueError(f"uszkodzony plik: {err}") from err


def from_csv(raw: bytes, today: date) -> list[Donation]:
    """Wczytuje plik z eksportu albo własny z tymi samymi kolumnami. Błąd podaje numer wiersza."""
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = raw.decode("cp1250")
    lines = content.splitlines()
    if not lines:
        raise ValueError("plik jest pusty")
    delimiter = ";" if ";" in lines[0] else ","
    reader = csv.DictReader(lines, delimiter=delimiter)
    reader.fieldnames = [f.strip().casefold() for f in reader.fieldnames or []]
    if not {"data", "rodzaj", "ilość_ml"} <= set(reader.fieldnames):
        raise ValueError("brakuje kolumn: data, rodzaj, ilość_ml")
    result = []
    for number, row in enumerate(_rows(reader), 2):
        get: dict[str, Any] = {k: (v or "").strip() for k, v in row.items() if isinstance(k, str) and not isinstance(v, list)}
        if not get.get("data"):
            continue
        if len(result) >= MAX_ROWS:
            raise ValueError("za dużo wierszy")
        try:
            kind, day, ml = _kind(get["rodzaj"]), _day(get["data"]), _int(get["ilość_ml"])
            if day > today or day.year < 1950:
                raise ValueError("data spoza zakresu")
            if not 1 <= ml <= 1000:
                raise ValueError("ilość musi być od 1 do 1000 ml")
            doses = float((get.get("dawki") or "1").replace(",", "."))
            plasma = min(_int(get.get("osocze_ml", "")), 1000) if kind == COMBO else 0
        except ValueError as err:
            raise ValueError(f"wiersz {number}: {err}") from err
        place = re.sub(r"^'(?=[=+\-@])", "", get.get("miejsce", ""))[:200]
        result.append(Donation(day, kind, ml, min(max(doses, 0), 3), place, plasma_ml=plasma))
    return result


def merge(old: list[Donation], new: list[Donation]) -> list[Donation]:
    """Tylko donacje, których jeszcze nie ma (ten sam dzień i rodzaj to ta sama donacja)."""
    known = {(d.day, d.kind) for d in old if not d.planned}
    result = []
    for donation in new:
        if (donation.day, donation.kind) not in known:
            known.add((donation.day, donation.kind))
            result.append(donation)
    return result


def backups(folder: Path, slug: str) -> Path | None:
    """Najnowsza kopia historii dawcy o tej nazwie."""
    pattern = re.compile(rf"{re.escape(slug)}-\d{{4}}-\d\d-\d\d-\d{{6}}\.csv")
    found = [p for p in folder.glob("*.csv") if pattern.fullmatch(p.name)] if folder.is_dir() else []
    return max(found, key=lambda p: p.name, default=None)
