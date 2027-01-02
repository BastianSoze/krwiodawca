"""Stacja krwiodawstwa użytkownika: lista punktów, godziny i komunikaty o zmianach."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit

from bs4 import BeautifulSoup, Tag

from . import geo
from .const import CENTRES
from .parsers import text
from .web import safe

URL_POINTS = "https://krwiodawcy.org/punkty-krwiodawstwa/index.html"
MAX_FOLLOWED = 3
MONTHS = ["stycz", "lut", "mar", "kwie", "maj", "czerw", "lip", "sierp", "wrze", "paźdz", "listop", "grud"]
DAY = re.compile(
    r"(?<![\d.])(\d{1,2})(?:\.(\d{1,2})(?:\.(20\d\d))?(?![\d:])|\s+(" + "|".join(MONTHS) + r")\w*(?:\s+(20\d\d))?)", re.I
)
CHANGE = re.compile(
    r"nieczynn|zamknięt|awari|odwołan|wstrzyma|nie pracuj|nie będzie pracował|godzin|skrócon|przerw|zmian|dodatkow|czynn", re.I
)
STRONG = re.compile(r"nieczynn|zamknięt|awari|odwołan|wstrzyma|nie pracuj|przerwa techn", re.I)
CLOSED = re.compile(r"nieczynn|zamknięt|nie pracuj|nie będzie pracował|odwołan", re.I)
FOLLOW = re.compile(r"zmian\w*\s+(w\s+)?(organizacj|godzin|funkcjonowan|prac)|komunikat|nieczynn|awari|godzin\w*\s+(pracy|przyj)", re.I)
HOME_CHANGE = re.compile(r"zmian|skrócon|(inne|dodatkow\w*|nowe) godzin|godzin\w*\s+(pracy|otwarcia|przyj|rejestracji)", re.I)
DRIVE = re.compile(r"akcj|ambulans|krwiobus|pob[oó]r\w* krwi|szkoleni|kurs|przetarg|konkurs", re.I)
URGENT = re.compile(r"nieczynn|awari|wstrzyma|nie pracuj|przerwa techn", re.I)
# Dane ze strony centrum, stan na styczeń 2027
BUILTIN_DETAILS: dict[str, dict[str, Any]] = {
    "Lublin": {
        "name": "RCKiK w Lublinie",
        "address": "ul. Żołnierzy Niepodległej 8, 20-078 Lublin",
        "phone": "81 442 10 40",
        "phones": {"Telefon rejestracji": "81 442 10 40"},
        "url": "https://www.rckik.lublin.pl/",
        "hours": [
            {
                "tytuł": "Godziny rejestracji",
                "godziny": [
                    "poniedziałek: 7:00 - 13:30",
                    "wtorek: 7:00 - 17:00",
                    "środa: 7:00 - 13:30",
                    "czwartek: 7:00 - 17:00",
                    "piątek: 7:00 - 13:30",
                    "sobota: 7:30 - 13:30",
                ],
            }
        ],
    }
}
BLOCKS = ["p", "li", "div", "h1", "h2", "h3", "h4", "h5", "tr", "section", "article", "table", "ul", "ol", "header"]


def _key(*parts: str) -> str:
    return hashlib.md5("|".join(parts).casefold().encode(), usedforsecurity=False).hexdigest()[:12]


def parse_points(html: str) -> list[dict[str, Any]]:
    """Punkty krwiodawstwa w Polsce (krwiodawcy.org)."""
    points = []
    for section in BeautifulSoup(html, "html.parser").select(".kw-province"):
        voivodeship = text(section.find("h2")).casefold().removeprefix("województwo").strip()
        for card in section.select(".kw-card"):
            contacts = {
                text(c.select_one(".kw-contact-label")): text(c.select_one(".kw-contact-value"))
                for c in card.select(".kw-contact")
            }
            phones = {k: v for k, v in contacts.items() if k.startswith("Telefon") and v}
            phone = next((v for k, v in phones.items() if "rejestr" in k or "Dawc" in k), next(iter(phones.values()), ""))
            link = next((a["href"] for a in card.select("a.kw-action[href]") if "Strona" in text(a)), "")
            hours = []
            for block in card.select(".kw-info-block"):
                body = text(block.select_one(".kw-info-content"))
                body = re.sub(r"(?<![-–,])(?<!\bi)(?<!\bdo)\s+(?=(?:poniedziałek|wtorek|środa|czwartek|piątek|sobota|niedziela)\b)", "\n", body)
                hours.append({"tytuł": text(block.find("h4")), "godziny": body.split("\n")})
            city, address = text(card.select_one(".kw-city")), contacts.get("Adres punktu", "")
            points.append(
                {
                    "id": _key(city, address),
                    "city": city,
                    "kind": text(card.select_one(".kw-kind")),
                    "name": text(card.find("h3")),
                    "address": address,
                    "phone": phone,
                    "phones": phones,
                    "url": safe(link),
                    "voivodeship": voivodeship,
                    "hours": hours,
                }
            )
    if not points:
        raise ValueError("układ listy punktów krwiodawstwa się zmienił")
    return points


def builtin() -> list[dict[str, Any]]:
    """Siedziby centrów na wypadek awarii listy punktów; resztę danych uzupełni pierwszy udany odczyt."""
    return [
        {
            "id": _key(city, BUILTIN_DETAILS.get(city, {}).get("address", "")),
            "city": city,
            "kind": "Centrum krwiodawstwa",
            "name": f"Centrum krwiodawstwa: {city}",
            "address": "",
            "phone": "",
            "phones": {},
            "url": url,
            "voivodeship": voivodeship,
            "hours": [],
            "builtin": True,
            **BUILTIN_DETAILS.get(city, {}),
        }
        for city, (voivodeship, _, _, url) in CENTRES.items()
    ]


def nearby(points: list[dict[str, Any]], lat: float, lon: float, radius: float, least: int = 3) -> list[dict[str, Any]]:
    """Punkty w promieniu od domu; gdy nie ma żadnego, kilka najbliższych."""
    found = []
    for point in points:
        places = [p for p in geo.places().get(geo.clean_town(point["city"]).casefold(), []) if p[2] == point["voivodeship"]]
        if point["city"] in CENTRES:
            places = [(CENTRES[point["city"]][1], CENTRES[point["city"]][2], point["voivodeship"], 0)]
        if places:
            best = max(places, key=lambda p: p[3])
            found.append({**point, "distance": round(geo.distance(lat, lon, best[0], best[1]))})
    found.sort(key=lambda p: (p["distance"], p["kind"] != "Centrum krwiodawstwa", p["name"]))
    return [p for p in found if p["distance"] <= radius] or found[:least]


WEEKDAYS = ["poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela"]


def holiday(day: date) -> bool:
    """Dni ustawowo wolne w Polsce, bez zwykłych niedziel."""
    a, b, c = day.year % 19, day.year // 100, day.year % 100
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    k = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    m = (a + 11 * h + 22 * k) // 451
    easter = date(day.year, (h + k - 7 * m + 114) // 31, (h + k - 7 * m + 114) % 31 + 1)
    fixed = {(1, 1), (1, 6), (5, 1), (5, 3), (8, 15), (11, 1), (11, 11), (12, 24), (12, 25), (12, 26)}
    return (day.month, day.day) in fixed or (day - easter).days in (0, 1, 49, 60)


def hours_on(point: dict[str, Any], day: date, closed: bool = False) -> list[str]:
    """Godziny w danym dniu; w święta i dni nieczynne nie pokazuje zwykłych. Puste, gdy lista ich nie podaje."""
    if closed:
        return ["Nieczynna"]
    if holiday(day):
        return ["Święto: zwykle nieczynna, zadzwoń przed wizytą"]
    found = []
    for block in point["hours"]:
        for line in block["godziny"]:
            name, _, value = line.partition(":")
            days = name.casefold()
            ends = [i for i, w in enumerate(WEEKDAYS) if re.search(rf"\b{w[:-1]}", days)]
            if not ends or not value.strip():
                continue
            span = range(ends[0], ends[-1] + 1) if re.search(r"[-–]", days) else ends
            if day.weekday() in span:
                found.append(f"{block['tytuł']}: {value.strip()}")
    return found


def same_point(points: list[dict[str, Any]], point: dict[str, Any]) -> dict[str, Any] | None:
    """Nasza stacja na świeżej liście, także po przeprowadzce; identyfikator zostaje ten sam."""
    found = next((p for p in points if p["id"] == point["id"]), None)
    if not found:
        named = [p for p in points if (p["city"], p["name"]) == (point["city"], point["name"])]
        if not named and point.get("builtin"):
            named = [p for p in points if p["city"] == point["city"] and p["kind"] == point["kind"]]
        found = named[0] if len(named) == 1 else None
    return {**found, "id": point["id"]} if found else None


def changes(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """Co się zmieniło w danych stacji."""
    result = []
    if old.get("address") != new["address"]:
        result.append(f"Nowy adres: {new['address']}")
    if old.get("phones", new["phones"]) != new["phones"]:
        result.append("Nowy telefon: " + ", ".join(new["phones"].values()))
    if old.get("hours") != new["hours"]:
        result += [f"{b['tytuł']}: {'; '.join(b['godziny'])}" for b in new["hours"]] or ["Godziny zniknęły z listy"]
    return result


def label(point: dict[str, Any]) -> str:
    """Opis na liście wyboru."""
    place = point["city"] if not point["address"] else point["address"] if point["city"].casefold() in point["address"].casefold() else f"{point['address']}, {point['city']}"
    return f"{place} ({point['kind'].casefold()}, {point['distance']} km)"


@dataclass(frozen=True)
class Notice:
    """Komunikat o zmianie pracy stacji."""

    text: str
    day: date | None = None
    closed: bool = False

    @property
    def key(self) -> str:
        return _key(self.day.isoformat() if self.day else "", self.text)

    def as_dict(self) -> dict[str, Any]:
        return {"data": self.day.isoformat() if self.day else None, "treść": self.text, "nieczynne": self.closed}


def _lines(html: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    for node in soup(["script", "style", "nav", "noscript", "footer", "form"]):
        node.decompose()
    root: Tag = soup.find("article") or soup.find("main") or soup.body or soup
    for node in root.find_all("br"):
        node.replace_with("\n")
    for node in root.find_all(BLOCKS):
        node.insert_before("\n")
        node.insert_after("\n")
    lines = [re.sub(r"\s+", " ", line).strip(" \u00a0-–•*") for line in root.get_text("").split("\n")]
    return [line for line in lines if line]


def _dates(line: str, today: date) -> list[date]:
    result = []
    for match in DAY.finditer(line):
        month = int(match[2]) if match[2] else next(i for i, m in enumerate(MONTHS, 1) if match[4].casefold().startswith(m))
        year = match[3] or match[5]
        try:
            day = date(int(year) if year else today.year, month, int(match[1]))
            if not year and (today - day).days > 180:  # „02.01” czytane w grudniu
                day = day.replace(year=today.year + 1)
        except ValueError:
            continue
        result.append(day)
    return result


def _section(line: str, city: str, main: bool) -> bool | None:
    """Czy nagłówek zaczyna część o naszej stacji. None = to nie jest nagłówek."""
    low = line.casefold()
    headed = re.match(r"(to|ot|oddział|terenowy oddział|siedziba|pozostałe oddziały|rckik|centrum)\b", low)
    if len(line) > 70 or not headed or not (line.endswith(":") or line.isupper()):
        return None
    if re.match(r"(siedziba|rckik|centrum)", low):
        return main
    if low.startswith("pozostałe"):
        return False
    stem = geo.clean_town(city).casefold()[: max(4, len(city) - 2)]
    return not main and stem in low


def parse_notices(html: str, point: dict[str, Any], today: date, front: bool = False) -> list[Notice]:
    """front = strona główna, na której są też akcje i ogłoszenia: liczą się tylko wyraźne zmiany. Aktualne zmiany z jednej strony; gdy strona ma części o oddziałach, bierze tylko naszą."""
    main = point["kind"] == "Centrum krwiodawstwa"
    lines = _lines(html)
    sections = any(_section(line, point["city"], main) is not None for line in lines)
    ours = not sections
    found: dict[str, Notice] = {}
    for line in lines:
        if (state := _section(line, point["city"], main)) is not None:
            ours = state
            continue
        if not ours or not 15 <= len(line) <= 400 or not CHANGE.search(line):
            continue
        if front and (DRIVE.search(line) or not (URGENT.search(line) or HOME_CHANGE.search(line))):
            continue
        days = _dates(line, today)
        if re.match(r"(aktualizacja|lublin,|dodano|opublikowano)", line.casefold()):
            continue
        if days:
            if max(days) < today:
                continue
            notice = Notice(line, min(d for d in days if d >= today), bool(CLOSED.search(line)))
        elif (URGENT if front else STRONG).search(line):
            notice = Notice(line)
        else:
            continue
        found.setdefault(notice.key, notice)
    return sorted(found.values(), key=lambda n: (n.day or today, n.text))


def follow(html: str, base: str) -> list[str]:
    """Podstrony centrum, które wyglądają na komunikaty o zmianach."""
    host = (urlsplit(base).hostname or "").removeprefix("www.")
    result: dict[str, None] = {}
    for link in BeautifulSoup(html, "html.parser").find_all("a", href=True):
        url = urljoin(base, link["href"]).split("#")[0]
        parts = urlsplit(url)
        if (
            parts.scheme in ("http", "https")
            and (parts.hostname or "").removeprefix("www.") == host
            and not re.search(r"\.(pdf|docx?|jpe?g|png)$", parts.path, re.I)
            and (FOLLOW.search(text(link)) or FOLLOW.search(parts.path.replace("-", " ").replace("_", " ")))
        ):
            result.setdefault(url, None)
    return list(result)[:MAX_FOLLOWED]


SOCIAL = {
    "facebook": {"facebook.com", "fb.com"},
    "x": {"x.com", "twitter.com"},
    "instagram": {"instagram.com"},
    "youtube": {"youtube.com"},
}
NOT_PROFILE = {
    "", "sharer", "sharer.php", "share", "share.php", "dialog", "plugins", "tr", "intent", "hashtag", "home", "login", "login.php",
    "watch", "embed", "events", "groups", "photo", "photo.php", "story.php", "permalink.php", "p", "reel", "search", "policies", "help", "i",
}  # fmt: skip


def profile(url: str) -> tuple[str, str] | None:
    """(serwis, czysty adres) dla linku do profilu; przyciski „udostępnij” i pojedyncze posty odpadają."""
    parts = urlsplit(url.strip())
    host = re.sub(r"^(www|m|mobile|pl-pl|web)\.", "", (parts.hostname or "").casefold())
    site = next((name for name, hosts in SOCIAL.items() if host in hosts), None)
    if not site or parts.scheme not in ("http", "https"):
        return None
    path = [p for p in parts.path.split("/") if p]
    first = path[0].casefold() if path else ""
    if first == "profile.php" and (found := parse_qs(parts.query).get("id")) and found[0].isdigit():
        return site, f"https://www.facebook.com/profile.php?id={found[0]}"
    deep = first in ("pages", "people", "channel", "c", "user")
    if first in NOT_PROFILE or first.endswith(".php") or (deep and len(path) < 2):
        return None
    keep = "/".join(path[: 3 if first in ("pages", "people") else 2 if deep else 1])
    return site, f"https://{'x.com' if site == 'x' else f'www.{site}.com'}/{keep}"


def social(html: str) -> dict[str, str]:
    """Profile centrum podane na jego własnej stronie, także w ramce „Lubię to”."""
    best: dict[str, tuple[int, str]] = {}
    for node in BeautifulSoup(html, "html.parser").find_all(["a", "iframe", "div"]):
        url = node.get("href") or node.get("data-href") or node.get("src") or node.get("data-src") or ""
        framed = bool("/plugins/" in url or node.get("data-href"))  # własna ramka, a nie baner partnera
        if "/plugins/" in url:
            url = parse_qs(urlsplit(url).query).get("href", [""])[0]
        if url.startswith("//"):
            url = f"https:{url}"
        if result := profile(url):
            site, address = result
            score = 2 * bool(re.search(r"krwio|krew|rckik|ckik", address, re.I)) + framed
            if site not in best or score > best[site][0]:
                best[site] = (score, address)
    return {site: address for site, (_, address) in best.items()}


def home(url: str) -> str:
    """Strona główna centrum."""
    parts = urlsplit(url)
    return f"https://{parts.hostname}/" if parts.hostname else ""
