"""Zasady dla dawców krwi w Polsce. Czyste funkcje, bez Home Assistant.

Źródła:
- odstępy i limity: rozporządzenie MZ, t.j. Dz.U. 2025 poz. 756, zał. nr 3,
- przeliczanie składników na krew pełną: Dz.U. 2024 poz. 1738,
- tytuły i zwolnienie od pracy: ustawa o publicznej służbie krwi, art. 6, 7 i 9,
- ulga: 130 zł/l za donacje do końca 2026 r., 260 zł/l od 1 stycznia 2027 r., limit 6% dochodu.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any
from uuid import uuid4

from .const import COMBO, FEMALE, PLASMA, PLATELETS, TYPES, WHOLE

# INTERVAL[obecna donacja][poprzednia donacja] = dni
INTERVAL: dict[str, dict[str, int]] = {
    WHOLE: {WHOLE: 56, PLATELETS: 2, PLASMA: 2, COMBO: 2},
    PLATELETS: {WHOLE: 28, PLATELETS: 14, PLASMA: 2, COMBO: 14},
    PLASMA: {WHOLE: 28, PLATELETS: 2, PLASMA: 14, COMBO: 14},
    COMBO: {WHOLE: 28, PLATELETS: 14, PLASMA: 14, COMBO: 14},
}
PLASMA_YEAR_LIMIT = 33
BADGES = {  # litry krwi pełnej: (III, II, I stopień)
    FEMALE: (5, 10, 15),
    "male": (6, 12, 18),
}
NATION_LITRES = 20
NEW_TABLE = date(2024, 8, 27)  # od tego dnia obowiązuje tabela z Dz.U. 2024 poz. 1738
MAX_TAX_SHARE = 6


@dataclass
class Donation:
    """Jedna donacja, oddana albo zaplanowana. Przy płytkach z osoczem ml to płytki, a plasma_ml to osocze."""

    day: date
    kind: str
    ml: int
    doses: float = 1.0
    place: str = ""
    planned: bool = False
    plasma_ml: int = 0
    id: str = field(default_factory=lambda: uuid4().hex[:12])

    @property
    def parts(self) -> dict[str, int]:
        """Ilość każdego składnika w ml."""
        if self.kind == COMBO:
            return {PLATELETS: self.ml, PLASMA: self.plasma_ml}
        return {self.kind: self.ml}

    @property
    def total(self) -> int:
        return sum(self.parts.values())

    @property
    def amount(self) -> str:
        """Opis ilości."""
        return f"{self.ml} ml + {self.plasma_ml} ml osocza" if self.kind == COMBO else f"{self.ml} ml"

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "day": self.day.isoformat(),
            "kind": self.kind,
            "ml": self.ml,
            "doses": self.doses,
            "place": self.place,
            "planned": self.planned,
            "plasma_ml": self.plasma_ml,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Donation:
        return cls(
            day=date.fromisoformat(raw["day"]),
            kind=raw["kind"],
            ml=int(raw["ml"]),
            doses=float(raw.get("doses", 1)),
            place=raw.get("place", ""),
            planned=bool(raw.get("planned", False)),
            plasma_ml=int(raw.get("plasma_ml", 0)),
            id=raw["id"],
        )


def year_before(day: date) -> date:
    """Ten sam dzień rok wcześniej (29 lutego -> 28 lutego)."""
    try:
        return day.replace(year=day.year - 1)
    except ValueError:
        return day.replace(year=day.year - 1, day=28)


def year_after(day: date) -> date:
    """Ten sam dzień rok później (29 lutego -> 1 marca)."""
    try:
        return day.replace(year=day.year + 1)
    except ValueError:
        return date(day.year + 1, 3, 1)


def done(donations: list[Donation], today: date) -> list[Donation]:
    """Donacje faktycznie oddane, od najstarszej."""
    return sorted((d for d in donations if not d.planned and d.day <= today), key=lambda d: d.day)


def year_limit(kind: str, sex: str) -> int | None:
    """Limit donacji w 12 miesięcy; płytki nie mają limitu rocznego."""
    if kind == WHOLE:
        return 4 if sex == FEMALE else 6
    return PLASMA_YEAR_LIMIT if kind in (PLASMA, COMBO) else None


def _counted(kind: str) -> tuple[str, ...]:
    """Osocze oddane razem z płytkami też wlicza się do limitu osocza."""
    return (PLASMA, COMBO) if kind in (PLASMA, COMBO) else (kind,)


def next_date(kind: str, sex: str, donations: list[Donation], today: date) -> date | None:
    """Najwcześniejszy dzień kolejnej donacji. None = brak historii, więc brak ograniczeń."""
    past = done(donations, today)
    if not past:
        return None
    result = max(d.day + timedelta(days=INTERVAL[kind][d.kind]) for d in past)
    if limit := year_limit(kind, sex):
        same = [d.day for d in past if d.kind in _counted(kind)]
        while len(window := [d for d in same if d > year_before(result)]) >= limit:
            result = year_after(window[len(window) - limit])
    return result


def too_soon(donation: Donation, donations: list[Donation], sex: str) -> date | None:
    """Gdy donacja jest za wcześnie po poprzednich, najwcześniejszy dozwolony dzień."""
    before = [d for d in donations if d.id != donation.id and not d.planned and d.day <= donation.day]
    first = next_date(donation.kind, sex, before, donation.day)
    return first if first and donation.day < first else None


def breaks(donations: list[Donation], sex: str, today: date) -> list[tuple[date, date, list[str]]]:
    """Trwające i nadchodzące przerwy: (pierwszy dzień, ostatni dzień, rodzaje, których nie można oddać)."""
    past = done(donations, today)
    found: dict[date, list[str]] = {}
    for kind in TYPES:
        if (when := next_date(kind, sex, donations, today)) and when > today:
            found.setdefault(when, []).append(kind)
    return [(past[-1].day + timedelta(days=1), when - timedelta(days=1), kinds) for when, kinds in sorted(found.items())]


def count_year(kind: str, donations: list[Donation], today: date) -> int:
    """Liczba donacji danego rodzaju w ostatnich 12 miesiącach."""
    return sum(1 for d in done(donations, today) if d.kind in _counted(kind) and d.day > year_before(today))


def badge_ml(donation: Donation) -> int:
    """Ile ml krwi pełnej liczy się do odznaki."""
    if donation.kind == WHOLE:
        return donation.ml
    plasma = donation.parts.get(PLASMA, 0)
    doses = donation.doses if PLATELETS in donation.parts else 0
    if donation.day < NEW_TABLE:  # wcześniej 3 l osocza albo 2 donacje płytek za 1 l krwi pełnej
        return round(plasma / 3) + (0 if doses < 0.5 else 500 if doses <= 1 else 1000)
    # tabela nie opisuje osocza ponad 300 ml z jedną dawką płytek; liczona jest ostrożniej, jak mniejsza donacja
    if donation.kind == COMBO and plasma >= 150 and doses >= 0.5:
        return 1200 if plasma > 300 and doses > 1 else 650
    if doses >= 0.5:
        return 500 if doses <= 1 else 1000
    if plasma >= 150:
        return 200 if plasma <= 600 else 250
    return 0


def badge(sex: str, litres: float) -> dict[str, Any]:
    """Obecny tytuł, następny próg i brakujące litry."""
    steps = BADGES[sex]
    names = ["ZHDK III stopnia", "ZHDK II stopnia", "ZHDK I stopnia"]
    title = "Honorowy Dawca Krwi" if litres > 0 else "brak donacji"
    nxt: tuple[str, int] | None = None
    for name, step in [*zip(names, steps, strict=True), ("Zasłużony dla Zdrowia Narodu", NATION_LITRES)]:
        if litres + 1e-9 >= step:
            title = name
        elif nxt is None:
            nxt = (name, step)
    return {
        "title": title,
        "next": nxt[0] if nxt else None,
        "threshold": nxt[1] if nxt else None,
        "missing": round(nxt[1] - litres, 3) if nxt else 0,
    }


def tax_rate(year: int) -> int:
    """Kwota odliczenia za litr krwi lub jej składnika."""
    return 260 if year >= 2027 else 130


def tax(donations: list[Donation], year: int, today: date) -> dict[str, Any]:
    """Odliczenie od dochodu za dany rok. Liczy się faktyczna objętość, bez przelicznika na krew pełną."""
    chosen = [d for d in done(donations, today) if d.day.year == year]
    by_kind = {k: sum(d.parts.get(k, 0) for d in chosen) for k in TYPES}
    litres = sum(by_kind.values()) / 1000
    amount = round(litres * tax_rate(year), 2)
    return {
        "amount": amount,
        "litres": round(litres, 3),
        "rate": tax_rate(year),
        "by_kind_ml": by_kind,
        "by_kind_pln": {k: round(v / 1000 * tax_rate(year), 2) for k, v in by_kind.items()},
        "saving_12": round(amount * 0.12, 2),
        "saving_32": round(amount * 0.32, 2),
        "income_needed": round(amount * 100 / MAX_TAX_SHARE, 2),
        "deadline": date(year + 1, 4, 30),
    }


def leave(donation: Donation) -> tuple[date, date]:
    """Zwolnienie od pracy: dzień donacji i następny dzień kalendarzowy."""
    return donation.day, donation.day + timedelta(days=1)


def drops(donation: Donation, sex: str, table: dict[str, int]) -> int:
    """Kropelki za donację według zasad edycji."""
    if donation.kind == WHOLE:
        return table[sex]
    return table[PLASMA] if donation.kind == PLASMA else table[PLATELETS]


def guide(sex: str) -> dict[str, list[str]]:
    """Najważniejsze zasady dla płci dawcy (Dz.U. 2025 poz. 756, zał. nr 2 i 3)."""
    woman = sex == FEMALE
    return {
        "przed_donacją": [
            "Bez alkoholu przez 48 godzin przed donacją",
            "Około 2 litrów płynów w ciągu doby, sen i lekki posiłek bez tłuszczu",
            "Mniej papierosów, dokument ze zdjęciem i PESEL",
            "Nie z katarem ani infekcją; o lekach powiedz lekarzowi",
        ],
        "wymagania": [
            "Wiek 18–65 lat (pierwszy raz po 60. i dalej po 65. roku życia: osobne zasady)",
            "Masa ciała co najmniej 50 kg",
            f"Hemoglobina co najmniej {'12,5' if woman else '13,5'} g/dl",
            "Ciśnienie najwyżej 160/100, tętno miarowe 50–100",
            "Do płytek: co najmniej 150 tys. płytek w mikrolitrze",
        ],
        "jak_często": [
            f"Krew pełna: najwyżej {year_limit(WHOLE, sex)} razy w 12 miesięcy, co 8 tygodni",
            f"Osocze: najwyżej {PLASMA_YEAR_LIMIT} razy w 12 miesięcy, co 2 tygodnie",
            "Płytki: co 2 tygodnie",
            "Osocze lub płytki po krwi pełnej: po 4 tygodniach",
            "Krew pełna po osoczu lub płytkach: po 48 godzinach, jeśli minęło 8 tygodni od ostatniej krwi pełnej",
            f"Po oddaniu dwóch jednostek krwinek czerwonych: {24 if woman else 16} tygodni przerwy",
        ],
        "dodatkowo": [
            "Ciąża i 6 miesięcy po porodzie lub zakończeniu ciąży: przerwa",
            "Płytki po przebytej ciąży: najpierw zapytaj w centrum. Mogą zostać przeciwciała anty-HLA, "
            "dlatego centrum może zlecić badanie albo zaproponować krew pełną lub osocze",
            "Okres: przepisy go nie wymieniają, ale wiele centrów prosi, żeby odczekać do 3 dni po nim",
        ]
        if woman
        else [],
    }
