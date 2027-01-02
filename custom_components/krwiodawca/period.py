"""Zasady dla dawczyń: okres, ciąża i czas po porodzie.

Obecne rozporządzenie (t.j. Dz.U. 2025 poz. 756) nie wymienia miesiączki wśród przeciwwskazań,
ale wiele centrów nadal podaje: w trakcie i 3 dni po niej. Ciąża: do 6 miesięcy po porodzie.
"""

from __future__ import annotations

from datetime import date, timedelta

PERIOD_STATES = {"on", "period", "menarche", "menstruation", "okres", "miesiączka", "true"}
PREGNANCY_STATES = {"pregnant", "postpartum", "ciąża"}
WAIT_DAYS = 3
RULE = (
    "Przepisy nie wymieniają już miesiączki jako przeciwwskazania, ale wiele centrów nadal prosi, "
    "żeby odczekać do 3 dni po jej zakończeniu."
)


def status(state: str | None, last_day: date | None, today: date) -> str:
    """none, now, after (3 dni po) albo pregnancy."""
    low = (state or "").casefold()
    if low in PREGNANCY_STATES:
        return "pregnancy"
    if low in PERIOD_STATES:
        return "now"
    if last_day and last_day <= today <= last_day + timedelta(days=WAIT_DAYS):
        return "after"
    return "none"


def reminder(kind: str, last_day: date | None) -> str | None:
    """Treść przypomnienia na samą górę."""
    if kind == "now":
        return f"Masz teraz okres. {RULE} Zanim pojedziesz, zadzwoń do swojej stacji. Przy osłabieniu lepiej przełożyć donację."
    if kind == "after" and last_day:
        free = last_day + timedelta(days=WAIT_DAYS + 1)
        return f"Okres właśnie się skończył. {RULE} Według tej zasady możesz oddać krew od {free:%d.%m.%Y}."
    if kind == "pregnancy":
        return "W ciąży i przez 6 miesięcy po porodzie lub zakończeniu ciąży krwi się nie oddaje. Wyjątki ustala lekarz."
    return None
