"""Program „Każda kropla jest cenna”: wykrywanie nowej edycji i zasady kropelek."""

from __future__ import annotations

import re
from datetime import date
from typing import Any
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from .const import FEMALE, MALE, PLASMA, PLATELETS
from .station import MONTHS

# Po stronie własnej stacji: kampania ogólnopolska i Narodowe Centrum Krwi, a na końcu źródła zapasowe
CAMPAIGN = "https://www.twojakrew.pl/program-lojalnosciowy/"
NCK = "https://www.gov.pl/web/nck"
PAGES = (CAMPAIGN, NCK, "https://krwiodawcy.org/program/", "https://krwiodawstwo.kalisz.pl/dokumenty-do-pobrania/")
# Zasady II edycji (2022–2026)
RULES: dict[str, int] = {FEMALE: 6, MALE: 4, PLASMA: 1, PLATELETS: 4, "invite": 1, "invite_limit": 4}


def _number(pattern: str, text: str) -> int | None:
    match = re.search(pattern, text, re.I)
    return int(match[1]) if match else None


def link(html: str, base: str) -> str | None:
    """Podstrona programu lojalnościowego w menu strony głównej, tylko w tej samej witrynie."""
    for a in BeautifulSoup(html, "html.parser").find_all("a", href=True):
        if re.search(r"program\w* lojaln", f"{a.get_text(' ')} {a.get('title') or ''}", re.I):
            url = urljoin(base, a["href"])
            if urlsplit(url).hostname == urlsplit(base).hostname and url.rstrip("/") != base.rstrip("/"):
                return url.replace("http://", "https://", 1)
    return None


def parse_program(html: str, front: bool = False) -> dict[str, Any] | None:
    """Nowa edycja, jeśli strona podaje jej lata albo dzień startu. Same zapowiedzi („planujemy”) nie wystarczą.

    front = strona główna centrum: są na niej też inne daty i edycje, więc liczy się tylko nazwa programu z latami.
    """
    soup = BeautifulSoup(html, "html.parser")
    for node in soup(["script", "style"]):
        node.decompose()
    text = re.sub(r"\s+", " ", soup.get_text(" "))
    start: date | None = None
    exact = False
    name = r"program\w* lojalnościow\w*" if front else r"(?:program\w* lojalnościow\w*|edycj\w*)"
    for match in re.finditer(name + r"[^.]{0,80}?(20\d\d)\s*[-–]\s*(20\d\d)", text, re.I):
        if int(match[1]) >= 2027:
            start = date(int(match[1]), 1, 1)
    months = "|".join(MONTHS)
    dates = rf"(?:od (?:dnia )?|start programu:? )(\d{{1,2}})(?:\.(\d{{1,2}})\.| ({months})\w* )(20\d\d)"
    for match in [] if front else re.finditer(dates, text, re.I):
        around = text[max(0, match.start() - 200) : match.end() + 200].casefold()
        if int(match[4]) < 2027 or "edycj" not in around and "lojalnościow" not in around:
            continue
        if re.search(r"planuj|planowan|zapowiad", around):
            continue
        month = int(match[2]) if match[2] else next(i for i, m in enumerate(MONTHS, 1) if match[3].casefold().startswith(m))
        try:
            start, exact = date(int(match[4]), month, int(match[1])), True
        except ValueError:
            continue
    if start is None:
        return None
    rules = dict(RULES)
    read = {
        MALE: _number(r"krwi pełnej\W{1,5}(\d+) kropel\w*\W{1,5}mężczy", text),
        FEMALE: _number(r"krwi pełnej[^.]{0,60}?(\d+) kropel\w*\W{1,5}kobiet", text),
        PLASMA: _number(r"oddanie osocza\W{1,5}(\d+) kropel", text),
        PLATELETS: _number(r"oddanie płytek(?: krwi)?\W{1,5}(\d+) kropel", text),
    }
    rules.update({k: v for k, v in read.items() if v})
    return {"start": start.isoformat(), "exact": exact, "rules": rules, "rules_read": any(read.values())}
