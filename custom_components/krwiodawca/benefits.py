"""Zniżki i uprawnienia poza paliwem, według tytułu dawcy i województwa. Stan na 1 stycznia 2027."""

from __future__ import annotations

from typing import Any

AS_OF = "2027-01-01"
TITLES = ["Honorowy Dawca Krwi", "ZHDK III stopnia", "ZHDK II stopnia", "ZHDK I stopnia", "Zasłużony dla Zdrowia Narodu"]
HDK, BRONZE, _, GOLD, NATION = range(len(TITLES))

URL_ALL = "https://krwiodawcy.org/korzysci-z-hdk"
URL_RAIL = "https://krwiodawcy.org/w-jakich-wojewodztwach-obowiazuja-ulgi-w-transporcie-kolejowym"
URL_CITY = "https://krwiodawcy.org/ulgi-w-komunikacji-miejskiej"

# (od tytułu, nazwa, opis, link)
COMMON: list[tuple[int, str, str, str]] = [
    (
        HDK,
        "Sklepy, hotele, restauracje, usługi",
        "Od 5 do 50% w firmach z akcji „Dawcom w Darze”, na legitymację HDK. Mapa punktów jest na stronie akcji.",
        "https://dawcomwdarze.pl/",
    ),
    (HDK, "Wyniki badań i zwrot dojazdu", "Bezpłatne wyniki badań krwi. O zwrot kosztów dojazdu zapytaj w centrum.", URL_ALL),
    (HDK, "KrewKarta", "Karta z grupą krwi po kilku donacjach, bezpłatnie lub za małą opłatą.", URL_ALL),
    (BRONZE, "Leki", "Część leków taniej albo bezpłatnie, na receptę z oznaczeniem ZK.", URL_ALL),
    (BRONZE, "Bez kolejki", "W przychodni i w aptece, po okazaniu legitymacji ZHDK.", URL_ALL),
]
_TICKETS = "bilet dobowy 1 zł, miesięczny 10 zł"
RAIL: dict[str, tuple[int, str]] = {
    "dolnośląskie": (GOLD, "Aglomeracja wrocławska: bezpłatnie w POLREGIO i Kolejach Dolnośląskich, z kartą URBANCARD."),
    "lubelskie": (GOLD, f"POLREGIO w województwie: {_TICKETS}."),
    "lubuskie": (GOLD, f"POLREGIO na wybranych odcinkach: {_TICKETS}."),
    "łódzkie": (GOLD, f"POLREGIO i ŁKA: {_TICKETS}."),
    "małopolskie": (GOLD, f"POLREGIO i Koleje Małopolskie: {_TICKETS}."),
    "mazowieckie": (GOLD, f"Koleje Mazowieckie i WKD: {_TICKETS}. W I i II strefie ZTM bezpłatnie."),
    "opolskie": (GOLD, f"POLREGIO na wybranych odcinkach: {_TICKETS}."),
    "podkarpackie": (GOLD, "POLREGIO: bilet jednorazowy 1 zł, miesięczny 10 zł."),
    "podlaskie": (GOLD, "POLREGIO: 30% zniżki na bilet jednorazowy."),
    "śląskie": (NATION, f"Koleje Śląskie: {_TICKETS}."),
    "świętokrzyskie": (GOLD, f"POLREGIO: {_TICKETS}."),
    "warmińsko-mazurskie": (GOLD, f"POLREGIO: {_TICKETS}."),
    "wielkopolskie": (GOLD, f"POLREGIO i Koleje Wielkopolskie: {_TICKETS}."),
}
LOCAL: dict[str, list[tuple[int, str, str, str]]] = {
    "lubelskie": [
        (
            GOLD,
            "Komunikacja miejska w Lublinie",
            "Przejazdy bezpłatne, na legitymację i dokument tożsamości.",
            "https://zdtm.lublin.eu/pl/ulgi-w-przejazdach/33.html",
        ),
        (HDK, "Parking przy centrum w Lublinie", "Bezpłatne miejsca dla krwiodawców. Zasady podaje centrum.", "https://www.rckik.lublin.pl/"),
    ],
}


def level(title: str) -> int:
    """Pozycja tytułu; -1 przed pierwszą donacją."""
    return TITLES.index(title) if title in TITLES else -1


def listing(title: str, voivodeship: str | None) -> list[dict[str, Any]]:
    """Tylko to, co dawca już odblokował."""
    items = [*COMMON, *LOCAL.get(voivodeship or "", [])]
    if voivodeship in RAIL:
        need, text = RAIL[voivodeship]
        items.append((need, "Kolej", text, URL_RAIL))
    if voivodeship not in LOCAL:
        items.append((BRONZE, "Komunikacja miejska", "Zależy od miasta, często dopiero od ZHDK I stopnia.", URL_CITY))
    mine = level(title)
    return [
        {"nazwa": name, "opis": text, "link": url, "od": TITLES[need]}
        for need, name, text, url in sorted(items, key=lambda i: i[0])
        if need <= mine
    ]


def unlocked(before: str, after: str, voivodeship: str | None) -> list[str]:
    """Nazwy zniżek, które doszły razem z nowym tytułem."""
    had = {i["nazwa"] for i in listing(before, voivodeship)}
    return [i["nazwa"] for i in listing(after, voivodeship) if i["nazwa"] not in had]
