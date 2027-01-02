"""Pochwały z humorem za donacje i odznaki. Bez form męskich i żeńskich, bo dawcą może być każdy."""

from __future__ import annotations

from datetime import date
from typing import Any

from . import rules
from .const import COMBO, PLASMA, PLATELETS, WHOLE
from .rules import Donation

EMPTY = "Tryb bohatera: wczytywanie… Pierwsza donacja odblokuje pierwszą pochwałę."

DONATION = {
    WHOLE: [
        "Pół litra postawione, i to bez kaca. Szacunek!",
        "Wampiry złożyły skargę: najlepszy towar znów poszedł do szpitala.",
        "Oficjalnie: w Twoich żyłach płynie dobro. Właśnie trochę go ubyło, ale szpik już dorabia.",
        "Komary z całego powiatu biją brawo. Na stojąco, bo inaczej nie umieją.",
        "Czekolada zjedzona z czystym sumieniem. To jedyna dieta, na której ktoś inny wraca do zdrowia.",
        "Lodówka w centrum krwiodawstwa ma nowego ulubieńca. Nie mów tej w domu.",
        "Szpik kostny melduje: nadgodziny przyjęte, morale wysokie, produkcja ruszyła.",
        "Jedno ukłucie, a punktów do karmy tyle, że licznik się przekręcił.",
        "Peleryna jest w praniu, więc dziś wystarczy plaster na zgięciu łokcia.",
        "Supermoc potwierdzona: ratowanie ludzi na leżąco.",
        "Krew nie woda, a mimo to polana za darmo. Klasa!",
        "Ktoś kiedyś powie „miałem szczęście”. To szczęście ma Twoją grupę krwi.",
    ],
    PLASMA: [
        "Płynne złoto oddane. Jubilerzy zazdroszczą, pacjenci dziękują.",
        "Osocze poszło w świat, krwinki wróciły do domu. Wycieczka udana!",
        "Kolor jak piwo, a pożytek znacznie większy.",
        "Maszyna zamruczała z zachwytu. To był osoczowy majstersztyk.",
        "Sezon na żółte trwa, a Ty jesteś w formie mistrzowskiej.",
        "Organizm zgłasza ubytek osocza i nadwyżkę satysfakcji.",
    ],
    PLATELETS: [
        "Płytki oddane! Glazurnik by tak nie położył.",
        "Małe, lepkie i bezcenne. Płytki, nie cukierki z recepcji.",
        "Wirówka zrobiła swoje, a Twoje płytki pomogą komuś zatkać dziurę. Dosłownie.",
        "Cierpliwość poziom: afereza. Medal za siedzenie należy się jak nic.",
        "Ekipa remontowa wysłana. Twoje płytki już szukają, co by tu załatać.",
        "Tyle siedzenia, a wynik lepszy niż po serialu.",
    ],
    COMBO: [
        "Zestaw powiększony: płytki i osocze. Frytek nie było, bohaterstwo w cenie.",
        "Dwa w jednym! Jak szampon z odżywką, tylko że ratuje życie.",
        "Promocja dnia: jedno wkłucie, dwa składniki. Księgowość od dobrych uczynków jest zachwycona.",
        "Płytki i osocze za jednym zamachem. Maszyna poprosiła o chwilę przerwy, Ty nie.",
    ],
}

BADGE = {
    "Honorowy Dawca Krwi": "Witamy w klubie! Składka członkowska opłacona. Kawa i czekolada w cenie.",
    "ZHDK III stopnia": "Brąz! To jedyne podium, na które trafia się na leżąco i z piłeczką w dłoni.",
    "ZHDK II stopnia": "Srebro! Tyle krwi, że Drakula prosi o autograf i plan treningowy.",
    "ZHDK I stopnia": "Złoto! Centrum krwiodawstwa rozważa nazwanie fotela Twoim imieniem.",
    "Zasłużony dla Zdrowia Narodu": "20 litrów! To więcej niż bak niejednego skutera, a zasięg: cały naród.",
}


def for_donations(donations: list[Donation], sex: str, earlier: float, today: date) -> list[dict[str, Any]]:
    """Pochwała dla każdej donacji po kolei; gdy donacja dała odznakę, także pochwała za odznakę."""
    counts: dict[str, int] = {}
    litres, title = earlier, rules.badge(sex, earlier)["title"]
    result = []
    for donation in rules.done(donations, today):
        texts = DONATION[donation.kind]
        number = counts.get(donation.kind, 0)
        counts[donation.kind] = number + 1
        litres += rules.badge_ml(donation) / 1000
        before, title = title, rules.badge(sex, round(litres, 3))["title"]
        result.append(
            {
                "id": donation.id,
                "day": donation.day,
                "kind": donation.kind,
                "text": texts[number % len(texts)],
                "badge": title if title != before else None,
                "badge_text": BADGE.get(title) if title != before else None,
            }
        )
    return result
