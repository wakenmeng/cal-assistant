"""The mock's test calendar: the hand-written meetings in demo.json near today, plus a year of
generated history and future either side.

Each week's meetings come from a random generator seeded by that week (ISO year and week), so a
date always gets the same meetings whatever day the mock starts. Every week has meetings on at
least `min_days_per_week` weekdays, inside the owner's hours (weekdays 9:00-17:00), and none overlap.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, timedelta

DAY_START, DAY_END = 9 * 60, 17 * 60  # the mock owner's hours, in minutes after midnight
LENGTHS = (30, 30, 30, 60, 15)  # event types the mock has: 15, 30 and 60 minutes


@dataclass(frozen=True)
class Planned:
    day: date
    start: int  # minutes after midnight, owner's time
    minutes: int
    name: str
    email: str
    title: str


def first_weekday(d: date) -> date:
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def plan(data: dict, today: date) -> list[Planned]:
    contacts = {c["name"]: c for c in data["contacts"]}
    gen = data.get("generate", {})
    taken: dict[date, list[tuple[int, int]]] = {}
    out: list[Planned] = []

    def place(day: date, start: int, minutes: int, name: str, title: str, email: str | None = None) -> bool:
        end = start + minutes
        if day.weekday() >= 5 or start < DAY_START or end > DAY_END:
            return False
        if any(start < b and a < end for a, b in taken.get(day, [])):
            return False
        taken.setdefault(day, []).append((start, end))
        out.append(Planned(day, start, minutes, name, email or contacts[name]["email"], title))
        return True

    # 1. The hand-written meetings, relative to today (scenarios and tests rely on these).
    weekdays = [first_weekday(today)]
    for m in data.get("meetings", []):
        while len(weekdays) <= m["day"]:
            weekdays.append(first_weekday(weekdays[-1] + timedelta(days=1)))
        hh, mm = map(int, m["time"].split(":"))
        place(weekdays[m["day"]], hh * 60 + mm, m.get("minutes", 30), m["name"], m["title"], m["email"])

    # 2. A year either side, week by week.
    lo = today - timedelta(days=gen.get("days_back", 365))
    hi = today + timedelta(days=gen.get("days_ahead", 365))
    min_days = gen.get("min_days_per_week", 4)
    extra_lo, extra_hi = gen.get("extra_per_day", [1, 3])
    pool = [c for c in data["contacts"]]
    week = lo - timedelta(days=lo.weekday())  # Monday
    while week <= hi:
        iso_year, iso_week, _ = week.isocalendar()
        rng = random.Random(f"{iso_year}-W{iso_week}")
        active = sorted(rng.sample(range(5), rng.choice([min_days, min_days, 5]) if min_days < 5 else 5))
        for wd in active:
            day = week + timedelta(days=wd)
            if not lo <= day <= hi:
                continue
            for r in data.get("recurring", []):
                if r["weekday"] == wd and iso_week % r.get("every_weeks", 1) == 0:
                    hh, mm = map(int, r["time"].split(":"))
                    place(day, hh * 60 + mm, r.get("minutes", 30), r["name"], r["title"])
            for _ in range(rng.randint(extra_lo, extra_hi)):
                person = rng.choice(pool)
                titles = _titles_for(person.get("role", ""), gen.get("titles", {}))
                title = f"{rng.choice(titles)} with {person['name'].split()[0]}"
                for _try in range(8):  # find a free slot on the half-hour grid
                    start = DAY_START + 30 * rng.randrange((DAY_END - DAY_START) // 30)
                    if place(day, start, rng.choice(LENGTHS), person["name"], title):
                        break
        week += timedelta(days=7)
    return out


def _titles_for(role: str, titles: dict[str, list[str]]) -> list[str]:
    role = role.lower()
    for key, options in titles.items():
        if key and key in role:
            return options
    return titles.get("", ["Meeting"])
