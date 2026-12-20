"""What the panel next to the chat shows.

A scene is {"name", "params", "data"}. The agent only ever picks the name and params, mostly without
extra work: the tools it calls anyway attach the matching scene to their result (ToolMessage.artifact),
and the UI gets it the moment the tool finishes, before the model has written its reply. `data` is
always built here, from cal.com and the contacts table, so nothing on the panel is the model's guess.

  day      one day, optionally with open times or a meeting being moved
  week     2-7 days side by side, optionally with open times
  month    one month, with the days of other months that share its weeks
  year     twelve small months, with how many meetings each day has
  people   everyone who matches a name
  compare  the owner's day next to another person's, and when both are free
  meeting  one meeting
  person   one contact: details, past and coming meetings
  canvas   a page the model composes from the blocks below, for everything else
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from app.calcom import Booking, CalError, CalNotFound, Range, merge
from app.db import Contact, name_key
from app.scheduling import GuardError, Scheduler

NEARBY = timedelta(days=60)  # how far to look for people and shared meetings


# ---------- canvas blocks: the vocabulary the model composes with ----------
# Blocks name a calculation instead of carrying numbers.

class Stat(BaseModel):
    """One big number."""
    type: Literal["stat"]
    metric: Literal["total_hours", "meeting_count", "longest_open_stretch"]
    label: str = Field("", max_length=120)


class Group(BaseModel):
    label: str = Field(max_length=40)
    title_contains: list[str] = Field(description="Words found in the meeting titles of this group")


class Bars(BaseModel):
    """Bar chart of meetings, split by person, title or day, or by your own groups of titles."""
    type: Literal["bars"]
    group_by: Literal["person", "title", "day", "custom"]
    measure: Literal["hours", "meetings"] = "hours"
    groups: list[Group] = Field(default_factory=list, description="Only for group_by=custom; the rest becomes Other")


class Days(BaseModel):
    """Each day as a strip of booked and open time, with its longest open stretch."""
    type: Literal["days"]


class Meetings(BaseModel):
    """List of meetings, optionally only those whose title or attendee contains some words."""
    type: Literal["meetings"]
    contains: str = ""


class Note(BaseModel):
    """One or two sentences of explanation."""
    type: Literal["note"]
    text: str = Field(max_length=400)


class Action(BaseModel):
    """A button that sends a message to the assistant as the user."""
    type: Literal["action"]
    label: str = Field(max_length=40)
    message: str = Field(max_length=200)


Block = Annotated[Stat | Bars | Days | Meetings | Note | Action, Field(discriminator="type")]


@dataclass
class Mutual:
    contact: Contact
    starts: list[datetime]
    theirs: list[Range] | None  # None: only the owner's calendar counts
    unread: bool = False  # they share a calendar, but cal.com could not be read just now


class Display:
    def __init__(self, sched: Scheduler):
        self.sched = sched

    def build(self, name: str, params: dict[str, Any]) -> dict:
        """Build a scene from its name and params. Raises GuardError when it can't be shown."""
        make = {"day": self.day, "week": self.week, "month": self.month, "year": self.year, "people": self.people, "compare": self.compare,
                "meeting": self.meeting, "person": self.person, "canvas": self.canvas}.get(name)
        if make is None:
            raise GuardError(f"Unknown view '{name}'.")
        return make(**params)

    # ---------- pieces ----------

    def event(self, b: Booking) -> dict:
        s = self.sched
        return {"id": b.uid, "title": b.title, "location": b.location, "status": b.status, "start": s.local_iso(b.start),
                "end": s.local_iso(b.end), "attendees": [{"name": a.name, "email": a.email} | ({} if a in b.guests else {"you": True})
                              for a in b.attendees]}

    def _starts(self, slots: list[datetime]) -> list[str]:
        return [self.sched.local_iso(x) for x in slots]

    def _nearby(self) -> list[Booking]:
        now = self.sched.now()
        return [b for b in self.sched.client.list_bookings(now - NEARBY, now + NEARBY) if b.status != "cancelled"]

    def _bookings(self, lo: date, hi: date) -> list[Booking]:
        """Like bookings_between, without its 31-day limit, which keeps the assistant's lists short."""
        after, before = self.sched.day_bounds(lo, lo)[0], self.sched.day_bounds(hi, hi)[1]
        return [b for b in self.sched.client.list_bookings(after, before) if b.status != "cancelled"]

    def _card(self, c: Contact, bookings: list[Booking]) -> dict:
        met = [b for b in bookings if b.end <= self.sched.now()
               and any(a.email.lower() == c.email.lower() for a in b.attendees)]
        return {"name": c.name, "email": c.email, "phone": c.phone, "role": c.role, "shared": bool(c.cal_username),
                "last_met": self.sched.local_iso(max(b.start for b in met)) if met else None}

    def contacts(self, query: str) -> tuple[list[Contact], list[Booking]]:
        """Saved contacts first, then people from nearby meetings. An empty query matches nobody."""
        key = name_key(query)
        if not key:
            return [], []
        found = self.sched.db.find_contacts(query)
        seen = {name_key(c.name) for c in found} | {c.email.lower() for c in found}
        try:
            bookings = self._nearby()
        except CalError:
            return found, []  # saved contacts are still useful if cal.com is down
        for b in bookings:
            for a in b.attendees:
                k = name_key(a.name or "")
                if a.email and (key in k or key == a.email.lower()) and k not in seen and a.email.lower() not in seen:
                    found.append(Contact(0, a.name or a.email, a.email, None, "booking"))
                    seen |= {k, a.email.lower()}
        return found[:6], bookings

    def one_contact(self, query: str) -> Contact:
        exact = self.sched.db.get_contact(query)
        if exact:
            return exact
        email = query.strip().lower()
        saved = next((c for c in self.sched.db.list_contacts() if c.email.lower() == email), None)
        if saved:
            return saved
        found, _ = self.contacts(query)
        same = [c for c in found if name_key(c.name) == name_key(query)]
        if len(same) == 1:
            return same[0]
        if not found:
            raise GuardError(f"No contact matches '{query}'.")
        if len(found) > 1:
            raise GuardError(f"Several people match '{query}': {', '.join(c.name for c in found)}. Ask which one.")
        return found[0]

    # ---------- scenes ----------

    def day(self, date: str, minutes: int | None = None, move: str | None = None, fresh: str | None = None,
            bookings: list[Booking] | None = None, slots: list[datetime] | None = None) -> dict:
        d = self.sched.parse_day(date)
        if bookings is None:
            bookings = self.sched.bookings_between(d, d)
        data: dict = {"events": [self.event(b) for b in bookings]}
        if minutes:
            data["open"] = self._starts(self.sched.free_slots(d, d, minutes, move) if slots is None else slots)
        return _scene("day", data, date=date, minutes=minutes, move=move, fresh=fresh)

    def week(self, start: str, end: str, minutes: int | None = None, move: str | None = None,
             bookings: list[Booking] | None = None, slots: list[datetime] | None = None) -> dict:
        lo, hi = self.sched.parse_day(start), self.sched.parse_day(end)
        if not 0 <= (hi - lo).days <= 6:
            raise GuardError("The week view shows at most 7 days.")
        if bookings is None:
            bookings = self.sched.bookings_between(lo, hi)
        data: dict = {"events": [self.event(b) for b in bookings]}
        if minutes:
            data["open"] = self._starts(self.sched.free_slots(lo, hi, minutes, move) if slots is None else slots)
        return _scene("week", data, start=start, end=end, minutes=minutes, move=move)

    def month(self, month: str) -> dict:
        """month is YYYY-MM. Weeks run Sunday to Saturday."""
        first = self.sched.parse_day(f"{month}-01")
        last = (first + timedelta(days=31)).replace(day=1) - timedelta(days=1)
        lo, hi = week_of(first)[0], week_of(last)[1]
        return _scene("month", {"start": lo.isoformat(), "end": hi.isoformat(),
                                "events": [self.event(b) for b in self._bookings(lo, hi)]}, month=month)

    def year(self, year: int) -> dict:
        first = self.sched.parse_day(f"{int(year):04d}-01-01")
        days: dict[str, int] = {}
        for b in self._bookings(first, first.replace(month=12, day=31)):
            d = b.start.astimezone(self.sched.tz).date().isoformat()
            days[d] = days.get(d, 0) + 1
        return _scene("year", {"days": days}, year=int(year))

    def people(self, query: str, found: tuple[list[Contact], list[Booking]] | None = None) -> dict:
        contacts, bookings = found or self.contacts(query)
        return _scene("people", {"people": [self._card(c, bookings) for c in contacts]}, query=query)

    def mutual(self, person: str, lo: date, hi: date, minutes: int, move: str | None = None) -> Mutual:
        """When both people are open. `theirs` is None if only the owner's calendar is readable.
        `move` is a meeting being moved: the time it takes now counts as free for both."""
        c = self.one_contact(person)
        mine = self.sched.free_slots(lo, hi, minutes, move)
        theirs, unread = self._their_free(c, lo, hi, minutes)
        length = timedelta(minutes=minutes)
        if theirs is not None and move:
            b = self.sched.find_booking(move)
            theirs = merge([*theirs, (b.start, b.end)])
        if theirs is not None:
            mine = [s for s in mine if any(a <= s and s + length <= b for a, b in theirs)]
        return Mutual(c, mine, theirs, unread)

    def _their_free(self, c: Contact, lo: date, hi: date, minutes: int) -> tuple[list[Range] | None, bool]:
        """Their free time, or None and whether that is only because cal.com could not be read."""
        if not c.cal_username:
            return None, False
        after, before = self.sched.day_bounds(lo, hi)
        after = max(after, self.sched.now())
        if after >= before:
            return [], False  # over: nothing can be booked, and cal.com refuses to answer
        try:
            return self.sched.client.public_free(c.cal_username, after, before, minutes), False
        except CalNotFound:
            return None, False
        except CalError:
            return None, True

    def compare(self, person: str, date: str, minutes: int = 30, move: str | None = None,
                both: Mutual | None = None) -> dict:
        d = self.sched.parse_day(date)
        both = both or self.mutual(person, d, d, minutes, move)
        slots = [s for s in both.starts if s.astimezone(self.sched.tz).date() == d]
        shared = both.theirs is not None
        data = {"events": [self.event(b) for b in self.sched.bookings_between(d, d)], "open": self._starts(slots),
                "person": self._card(both.contact, []) | {"shared": shared, "unread": both.unread},
                "busy": self._busy(both.theirs, d) if shared else [],
                "lengths": sorted({t.length for t in self.sched.event_types()})[:4]}
        return _scene("compare", data, person=person, date=date, minutes=minutes, move=move)

    def _busy(self, free: list[Range], d: date) -> list[dict]:
        """The gaps between their free times, within the hours the panel shows."""
        tz, out = self.sched.tz, []
        lo, hi = (datetime.combine(d, time(h), tz) for h in self.hours())
        # Before now nothing is bookable, which says nothing about whether they were busy.
        at = max(lo, self.sched.now().astimezone(tz))
        for s, e in [*free, (hi, hi)]:
            s, e = s.astimezone(tz), e.astimezone(tz)
            if e <= lo:
                continue
            s = min(s, hi)
            if s > at:
                out.append({"start": self.sched.local_iso(at), "end": self.sched.local_iso(s)})
            at = max(at, e)
        return out

    def hours(self) -> tuple[int, int]:
        lo, hi = self.sched.db.working_hours()
        lo, hi = 9 if lo is None else lo, 18 if hi is None else hi
        return (lo, min(hi, 23)) if lo < hi else (9, 18)

    def meeting(self, booking_id: str) -> dict:
        b = self.sched.find_booking(booking_id)
        if b.status == "cancelled":
            raise GuardError(f"'{b.title}' is cancelled.")
        people = []
        for a in b.attendees:
            saved = next((c for c in self.sched.db.list_contacts() if c.email.lower() == a.email.lower()), None)
            people.append(self._card(saved or Contact(0, a.name or a.email, a.email, None, "booking"), [])
                          | {"you": a not in b.guests})
        return _scene("meeting", {"event": self.event(b) | {"description": b.description, "minutes": b.minutes},
                                  "people": people},
                      booking_id=booking_id)

    def person(self, name: str) -> dict:
        c, bookings = self.one_contact(name), self._nearby()
        with_them = [b for b in bookings if any(a.email.lower() == c.email.lower() for a in b.attendees)]
        now = self.sched.now()
        return _scene("person", {
            "person": self._card(c, bookings),
            "coming": [self.event(b) for b in with_them if b.end > now][:5],
            "past": [self.event(b) for b in reversed(with_them) if b.end <= now][:5]}, name=name)

    def canvas(self, title: str, start: str, end: str, blocks: list) -> dict:
        lo, hi = self.sched.parse_day(start), self.sched.parse_day(end)
        bookings = self.sched.bookings_between(lo, hi)
        parsed = [b if isinstance(b, BaseModel) else _BlockHolder(block=b).block for b in blocks][:8]
        out = [self._fill(b, bookings, lo, hi) for b in parsed]
        return _scene("canvas", {"blocks": out}, title=title[:80], start=start, end=end,
                      blocks=[b.model_dump() for b in parsed])

    # ---------- canvas calculations ----------

    def _fill(self, b: BaseModel, bookings: list[Booking], lo: date, hi: date) -> dict:
        out = b.model_dump()
        if isinstance(b, Stat):
            if b.metric == "total_hours":
                out["value"] = _hours(sum(x.minutes for x in bookings))
            elif b.metric == "meeting_count":
                out["value"] = f"{len(bookings)} meeting{'' if len(bookings) == 1 else 's'}"
            else:
                best = self._open_days(bookings, lo, hi)[:1]
                out["value"] = datetime.fromisoformat(best[0]["date"]).strftime("%A") if best else "None"
                if best:
                    g = [datetime.fromisoformat(x).strftime("%-I:%M %p") for x in best[0]["gap"]]
                    out["label"] = f"{g[0]} to {g[1]} is open"
        elif isinstance(b, Bars):
            totals: dict[str, int] = {}
            for x in bookings:
                for key in self._keys(b, x):
                    totals[key] = totals.get(key, 0) + (x.minutes if b.measure == "hours" else 1)
            rows = list(totals.items()) if b.group_by == "day" else sorted(totals.items(), key=lambda r: -r[1])[:8]
            out["rows"] = [{"label": k, "value": v, "text": _hours(v, short=True) if b.measure == "hours" else str(v)}
                           for k, v in rows]
        elif isinstance(b, Days):
            out["hours"], out["rows"] = self.hours(), sorted(self._open_days(bookings, lo, hi)[:7], key=lambda r: r["date"])
        elif isinstance(b, Meetings):
            q = b.contains.lower()
            hits = [x for x in bookings if q in x.title.lower() or any(q in (a.name + a.email).lower() for a in x.attendees)]
            out["events"], out["more"] = [self.event(x) for x in hits[:8]], max(0, len(hits) - 8)
        return out

    def _keys(self, b: Bars, x: Booking) -> list[str]:
        if b.group_by == "person":
            return [a.name or a.email for a in x.attendees] or ["No attendee"]
        if b.group_by == "day":
            return [x.start.astimezone(self.sched.tz).strftime("%a %b %-d")]
        if b.group_by == "title":
            return [x.title]
        t = x.title.lower()
        return [next((g.label for g in b.groups if any(w.lower() in t for w in g.title_contains if w)), "Other")]

    def _open_days(self, bookings: list[Booking], lo: date, hi: date) -> list[dict]:
        """Weekdays from now on, with the longest open stretch in the owner's day."""
        tz, (first, last), rows = self.sched.tz, self.hours(), []
        d = max(lo, self.sched.now().astimezone(tz).date())
        while d <= hi:
            if d.weekday() < 5:
                at = max(datetime.combine(d, time(first), tz), self.sched.now().astimezone(tz))
                close = datetime.combine(d, time(last), tz)
                todays = sorted((x for x in bookings if x.start.astimezone(tz).date() == d), key=lambda x: x.start)
                best = (at, at)
                for s, e in [*((x.start, x.end) for x in todays), (close, close)]:
                    s = min(s.astimezone(tz), close)
                    if s - at > best[1] - best[0]:
                        best = (at, s)
                    at = max(at, e.astimezone(tz))
                if best[1] > best[0]:
                    rows.append({"date": d.isoformat(), "gap": [self.sched.local_iso(x) for x in best],
                                 "text": _hours(int((best[1] - best[0]).total_seconds() // 60), short=True) + " open",
                                 "minutes": (best[1] - best[0]).total_seconds() // 60,
                                 "events": [self.event(x) for x in todays]})
            d += timedelta(days=1)
        return sorted(rows, key=lambda r: -r["minutes"])


class _BlockHolder(BaseModel):
    block: Block


def week_of(d: date) -> tuple[date, date]:
    """Sunday to Saturday, as in Google Calendar's default week."""
    start = d - timedelta(days=(d.weekday() + 1) % 7)
    return start, start + timedelta(days=6)


def _scene(scene: str, data: dict, /, **params) -> dict:
    return {"name": scene, "params": {k: v for k, v in params.items() if v is not None}, "data": data}


def _hours(minutes: int, short: bool = False) -> str:
    n = f"{minutes / 60:.1f}".removesuffix(".0")
    return f"{n} h" if short else f"{n} hour{'' if n == '1' else 's'}"


def canvas_text(scene: dict) -> str:
    """The computed numbers, so the model can talk about what it just drew."""
    lines = []
    for b in scene["data"]["blocks"]:
        if b["type"] == "stat":
            lines.append(f"{b['metric']}: {b['value']}" + (f" ({b['label']})" if b["metric"] == "longest_open_stretch" else ""))
        elif b["type"] == "bars":
            lines.append(f"{b['measure']} by {b['group_by']}: " + (", ".join(f"{r['label']} {r['text']}" for r in b["rows"]) or "nothing"))
        elif b["type"] == "days":
            lines.append("longest open stretch: " + "; ".join(f"{r['date']} {r['gap'][0][11:]}-{r['gap'][1][11:]}" for r in b["rows"]))
        elif b["type"] == "meetings":
            lines.append(f"{len(b['events']) + b['more']} meetings listed")
    return "\n".join(lines)
