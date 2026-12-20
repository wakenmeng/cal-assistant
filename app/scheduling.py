"""Deterministic scheduling rules.

The model proposes actions; this module decides whether they are allowed.
Every write is checked twice: once before the user is asked to confirm (so we
never show a confirm card for an impossible action) and again right before the
cal.com call (the calendar may have changed while the user was deciding).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.calcom import WEEKDAYS, Attendee, Booking, CalClient, CalError, CalNotFound, CalUnknown, EventType, Schedule
from app.db import Database

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class GuardError(Exception):
    """The proposed action breaks a rule. The message tells the model what to do instead."""


@dataclass
class Scheduler:
    client: CalClient
    timezone: str
    default_event_type_id: int | None = None
    # Injectable clock so evals can replay scenarios at a fixed "now".
    clock: Callable[[], datetime] | None = None
    # The assistant's own tables (owner settings, contacts, notes, action log).
    db: Database | None = None

    def __post_init__(self):
        self.tz = ZoneInfo(self.timezone)
        self._event_types: list[EventType] | None = None
        if self.db is None:
            self.db = Database(":memory:")
        self.db.ensure_owner(self.timezone)

    # ---------- time helpers ----------

    def now(self) -> datetime:
        return self.clock() if self.clock else datetime.now(UTC)

    def parse_local(self, value: str, timezone: str | None = None) -> datetime:
        """'2026-06-19T14:00' in the owner's zone (or `timezone`) -> aware UTC datetime."""
        try:
            dt = datetime.fromisoformat(value.strip())
        except ValueError as e:
            raise GuardError(f"'{value}' is not a valid time. Use YYYY-MM-DDTHH:MM.") from e
        if dt.tzinfo is None:
            try:
                zone = ZoneInfo(timezone) if timezone else self.tz
            except (ZoneInfoNotFoundError, ValueError) as e:
                raise GuardError(f"Unknown time zone '{timezone}'. Use an IANA name like America/New_York.") from e
            dt = dt.replace(tzinfo=zone)
        return dt.astimezone(UTC)

    def parse_day(self, value: str) -> date:
        try:
            return date.fromisoformat(value.strip())
        except ValueError as e:
            raise GuardError(f"'{value}' is not a valid date. Use YYYY-MM-DD.") from e

    def day_bounds(self, start: date, end: date) -> tuple[datetime, datetime]:
        if end < start:
            raise GuardError("end_date is before start_date.")
        if (end - start).days > 31:
            raise GuardError("Ask for at most 31 days at a time.")
        lo = datetime.combine(start, time(0), self.tz).astimezone(UTC)
        hi = datetime.combine(end + timedelta(days=1), time(0), self.tz).astimezone(UTC)
        return lo, hi

    def fmt(self, dt: datetime) -> str:
        return dt.astimezone(self.tz).strftime("%a %b %-d, %-I:%M %p")

    def fmt_time(self, dt: datetime) -> str:
        return dt.astimezone(self.tz).strftime("%-I:%M %p")

    def local_iso(self, dt: datetime) -> str:
        return dt.astimezone(self.tz).strftime("%Y-%m-%dT%H:%M")

    # ---------- event types ----------

    def event_types(self) -> list[EventType]:
        if self._event_types is None:
            self._event_types = self.client.event_types()
        return self._event_types

    def event_type_for(self, minutes: int) -> EventType:
        types = self.event_types()
        if self.default_event_type_id is not None:
            preferred = [t for t in types if t.id == self.default_event_type_id and t.length == minutes]
            if preferred:
                return preferred[0]
        for t in types:
            if t.length == minutes:
                return t
        lengths = sorted({t.length for t in types})
        raise GuardError(f"No {minutes}-minute meeting type exists. Available lengths: {lengths} minutes.")

    # ---------- reads ----------

    def bookings_between(self, start: date, end: date) -> list[Booking]:
        lo, hi = self.day_bounds(start, end)
        return [b for b in self.client.list_bookings(lo, hi) if b.status != "cancelled"]

    def free_slots(self, start: date, end: date, minutes: int, reschedule_uid: str | None = None) -> list[datetime]:
        """Open start times. When moving a meeting, its own event type and length count, not `minutes`."""
        lo, hi = self.day_bounds(start, end)
        if max(lo, self.now()) >= hi:
            return []
        moving = self.find_booking(reschedule_uid) if reschedule_uid else None
        return self._open(lo, hi, moving.minutes if moving else minutes, moving)

    def _open(self, lo: datetime, hi: datetime, minutes: int, moving: Booking | None = None) -> list[datetime]:
        type_id = (moving and moving.event_type_id)
        if type_id is None:
            type_id = self.event_type_for(minutes).id
        slots = self.client.free_slots(type_id, max(lo, self.now()), hi, moving.uid if moving else None)
        return [s for s in slots if self.within_hours(s, minutes)]

    # ---------- owner's meeting hours (from the owner table, enforced here) ----------

    def hours_label(self) -> str | None:
        start, end = self.db.working_hours()
        if start is None and end is None:
            return None
        def h(x):
            return self.fmt_time(datetime.combine(date.today(), time(x % 24), self.tz)) if x is not None else None
        if start is not None and end is not None:
            return f"{h(start)}–{h(end)}"
        return f"from {h(start)}" if start is not None else f"until {h(end)}"

    def within_hours(self, start: datetime, minutes: int) -> bool:
        lo, hi = self.db.working_hours()
        local = start.astimezone(self.tz)
        begin = local.hour * 60 + local.minute  # minutes since local midnight
        return (lo is None or begin >= lo * 60) and (hi is None or begin + minutes <= hi * 60)

    def _require_free(self, start: datetime, minutes: int, moving: Booking | None = None) -> None:
        if start <= self.now():
            raise GuardError(f"{self.fmt(start)} is in the past. Pick a future time.")
        day = start.astimezone(self.tz).date()
        slots = self._open(*self.day_bounds(day, day), minutes, moving)
        if not self.within_hours(start, minutes):
            options = ", ".join(self.fmt_time(s) for s in slots[:6]) or "none that day"
            raise GuardError(
                f"{self.fmt(start)} is outside the owner's meeting hours ({self.hours_label()}). "
                f"Open times inside them that day: {options}. If the user wants this time anyway, "
                "ask whether to change their meeting hours."
            )
        if start not in slots:
            options = ", ".join(self.fmt_time(s) for s in slots[:6]) or "none that day"
            raise GuardError(
                f"{self.fmt(start)} is not an open slot. Open {minutes}-minute slots that day: {options}. "
                "Offer these to the user instead of guessing."
            )

    def find_booking(self, uid: str) -> Booking:
        """Live from cal.com. An outage stays a CalError, so it is never reported as a wrong id."""
        try:
            return self.client.get_booking(uid)
        except CalNotFound as e:
            raise GuardError(f"Booking {uid} was not found. List events first to get the right id.") from e

    def _active_booking(self, uid: str) -> Booking:
        b = self.find_booking(uid)
        if b.status == "cancelled":
            raise GuardError(f"'{b.title}' ({self.fmt(b.start)}) is already cancelled.")
        if b.start <= self.now():
            raise GuardError(f"'{b.title}' has already started or passed; it can't be changed.")
        return b

    # ---------- write checks: return a preview for the confirm card ----------

    def check_book(self, start: str, duration_minutes: int, attendee_name: str, attendee_email: str,
                   title: str | None = None, timezone: str | None = None) -> dict:
        if not attendee_name.strip():
            raise GuardError("Ask the user for the attendee's name.")
        if not EMAIL_RE.match(attendee_email.strip()):
            raise GuardError(f"'{attendee_email}' is not a valid email. Ask the user for the attendee's email.")
        when = self.parse_local(start, timezone)
        et = self.event_type_for(duration_minutes)
        self._require_free(when, duration_minutes)
        day = when.astimezone(self.tz).date()
        for b in self.bookings_between(day, day):
            if b.start == when and any(a.email.lower() == attendee_email.lower() for a in b.attendees):
                raise GuardError(f"This meeting already exists (booking {b.uid}). Don't book it twice.")
        end = when + timedelta(minutes=duration_minutes)
        return {
            "kind": "book",
            # cal.com names the booking after the event type; show that, not a made-up title.
            "title": f"{et.title} with {attendee_name}",
            "topic": title,
            "start": self.local_iso(when),
            "end": self.local_iso(end),
            "label": f"{self.fmt(when)} – {self.fmt_time(end)}",
            "attendee": {"name": attendee_name, "email": attendee_email},
            "notice": f"An invite will be sent to {attendee_email}.",
        }

    def check_offer(self, times: list[str], minutes: int = 30, moving: str | None = None) -> list[datetime]:
        """Times the assistant wants to offer as buttons. Every one must be open right now."""
        when = sorted({self.parse_local(t) for t in times})
        if not when:
            raise GuardError("No times to offer.")
        days = [w.astimezone(self.tz).date() for w in when]
        free = set(self.free_slots(days[0], days[-1], minutes, moving))
        if bad := [self.fmt(w) for w in when if w not in free]:
            raise GuardError(f"Not open: {', '.join(bad)}. Offer only times a tool returned.")
        return when

    def check_cancel(self, booking_uid: str) -> dict:
        b = self._active_booking(booking_uid)
        return {
            "kind": "cancel",
            "uid": b.uid,
            "title": b.title,
            "start": self.local_iso(b.start),
            "end": self.local_iso(b.end),
            "label": f"{self.fmt(b.start)} – {self.fmt_time(b.end)}",
            **self._informs(b, "will receive a cancellation email."),
        }

    def check_reschedule(self, booking_uid: str, new_start: str, timezone: str | None = None) -> dict:
        b = self._active_booking(booking_uid)
        when = self.parse_local(new_start, timezone)
        if when == b.start:
            raise GuardError("The new time is the same as the current time.")
        self._require_free(when, b.minutes, moving=b)
        return {
            "kind": "reschedule",
            "uid": b.uid,
            "title": b.title,
            "from": self.local_iso(b.start),
            "start": self.local_iso(when),
            "end": self.local_iso(when + (b.end - b.start)),
            "label": f"{self.fmt(b.start)} → {self.fmt(when)}",
            **self._informs(b, "will be notified."),
        }

    def _informs(self, b: Booking, what: str) -> dict:
        who = names(b.guests)
        return {"notify": who, "notice": f"{who} {what}" if who else "Only you are in this meeting. Nobody else is notified."}

    # ---------- edits made by hand on the panel: the Save button is the confirmation ----------

    def edit(self, uid: str, start: str | None = None, location: str | None = None,
             guests: list[dict] | None = None, message: str | None = None) -> dict:
        """Check every change first, then make them. cal.com emails the guests about each one.

        The move goes first: it gives the booking a new id, and new guests should only see the final time.
        If a later step fails, `error` says so and `text` says what did change."""
        b = self._active_booking(uid)
        when = self.parse_local(start) if start else None
        if when == b.start:
            when = None
        place = (location or "").strip()
        if len(place) > 300:
            raise GuardError("That location is too long.")
        if place == b.location:
            place = ""
        known, new = {a.email.lower() for a in b.attendees} | {h.lower() for h in b.hosts}, []
        for g in guests or []:
            email = (g.get("email") or "").strip()
            if not EMAIL_RE.match(email):
                raise GuardError(f"'{email}' is not a valid email.")
            if email.lower() not in known:
                known.add(email.lower())
                new.append(Attendee((g.get("name") or "").strip()[:100] or email.split("@")[0], email))
        if not (when or place or new):
            raise GuardError("Nothing has changed.")
        if len(new) > 10:
            raise GuardError("Add at most 10 guests at a time.")
        if when:
            try:
                self._require_free(when, b.minutes, moving=b)
            except GuardError as e:  # its text is written for the model
                raise GuardError(f"{self.fmt(when)} isn't open any more. Pick another time.") from e
        steps = []
        if when:
            steps.append((lambda i: self.client.reschedule_booking(i, when, (message or "").strip()[:500] or None),
                          f"moved to {self.fmt(when)}"))
        if place:
            steps.append((lambda i: self.client.set_location(i, place), "location updated"))
        if new:
            steps.append((lambda i: self.client.add_guests(i, new), f"{names(new)} added"))
        told, done, error = names(b.guests), [], None
        for step, label in steps:
            try:
                b = step(b.uid)
                done.append(label)
            except CalError as e:
                if not done:
                    raise
                error = (f"{e} The rest may or may not be saved, so check the meeting." if isinstance(e, CalUnknown)
                         else f"The rest was not saved: {e}")
                break
        if new and f"{names(new)} added" in done:
            told = ", ".join(x for x in (told, names(new)) if x)
        return {"uid": b.uid, "text": f"'{b.title}': {', '.join(done)}.", "told": told, "error": error}

    def cancel(self, uid: str, message: str | None = None) -> dict:
        p = self.check_cancel(uid)
        self.client.cancel_booking(uid, (message or "").strip()[:500] or None)
        return {"uid": uid, "text": f"Cancelled '{p['title']}' ({p['label']}).", "told": p["notify"], "error": None}


    # ---------- availability: when the owner can be booked on cal.com ----------

    def availability_text(self) -> str:
        """The weekly hours and the dates from today on that differ, for the model."""
        sch = self.client.schedule()
        week = "; ".join(f"every {_days_label(a['days'])} {self._range(a['startTime'], a['endTime'])}"
                         for a in sch.availability) or "no weekly hours"
        today = self.now().astimezone(self.tz).date()
        dates = sorted({o["date"] for o in sch.overrides if o["date"] >= today.isoformat()})
        diff = "; ".join(f"{self._day(date.fromisoformat(d))} {self._hours(sch, date.fromisoformat(d))}" for d in dates)
        return f"Weekly: {week}. Dates that differ: {diff or 'none'}. Times are in {sch.timezone}."

    def plan_hours(self, date_: str | None = None, weekdays: list[str] | None = None, start_time: str | None = None,
                   end_time: str | None = None, usual: bool = False) -> tuple[dict, Schedule, dict]:
        """Check a change to the owner's availability. Returns the confirm-card preview, the schedule as it
        is now, and the lists to send to cal.com (each replaces cal.com's whole list)."""
        if bool(date_) == bool(weekdays):
            raise GuardError("Pass either date (one day) or weekdays (every week), not both or neither.")
        if (start_time is None) != (end_time is None):
            raise GuardError("Pass both start_time and end_time to open hours, or neither to close the day.")
        if usual and (weekdays or start_time):
            raise GuardError("usual=true only goes with a date, and no times: it drops that date's special hours.")
        opening = start_time is not None
        if opening:
            start, end = _clock(start_time), _clock(end_time)
            if start >= end:
                raise GuardError("end_time must be after start_time, on the same day.")
            hours = f"{self._range(start, end)}"
        sch = self.client.schedule()
        if sch.timezone != self.timezone:
            raise GuardError(f"cal.com keeps these hours in {sch.timezone}, not {self.timezone}. "
                             "Ask the user to change it on cal.com.")
        notice = "Your availability on cal.com changes: anyone booking you there sees it too."
        if date_:
            day = self.parse_day(date_)
            if day < self.now().astimezone(self.tz).date():
                raise GuardError(f"{self._day(day)} is in the past.")
            others = [o for o in sch.overrides if o["date"] != day.isoformat()]
            if usual:
                overrides = others
            else:
                slot = {"date": day.isoformat(), "startTime": start_time, "endTime": end_time} if opening else \
                       {"date": day.isoformat(), "startTime": "00:00", "endTime": "00:00"}
                overrides = sorted([*others, slot], key=lambda o: (o["date"], o["startTime"]))
            send, after = {"overrides": overrides}, Schedule(sch.id, sch.timezone, sch.availability, overrides)
            when, was, now_ = self._day(day), self._hours(sch, day), self._hours(after, day)
            if not opening:
                kept = [b for b in self.bookings_between(day, day) if b.start > self.now()]
                if kept:
                    notice += f" The {len(kept)} meeting{'s' if len(kept) > 1 else ''} already booked that day stay."
        else:
            days = [_weekday(w) for w in weekdays]
            days = [d for d in WEEKDAYS if d in days]
            availability = [{**a, "days": [d for d in a["days"] if d not in days]} for a in sch.availability]
            availability = [a for a in availability if a["days"]]
            if opening:
                availability.append({"days": days, "startTime": start_time, "endTime": end_time})
            send, after = {"availability": availability}, Schedule(sch.id, sch.timezone, availability, sch.overrides)
            when = f"Every {_days_label(days)}"
            weekly = Schedule(sch.id, sch.timezone, sch.availability, [])
            was = "; ".join(sorted({self._hours(weekly, _next(d)) for d in days}))
            now_ = hours if opening else "not bookable"
        same = (after.hours(day) == sch.hours(day)) if date_ else after.availability == sch.availability
        if same:
            raise GuardError(f"{when} is already {now_}. Nothing to change.")
        if opening and self.hours_label():
            notice += f" Your own meeting-hours limit ({self.hours_label()}) still applies."
        question = (f"Go back to the usual hours on {when} ({now_})?" if usual else
                    f"Open {when}, {now_}, for meetings?" if opening else f"Make {when} not bookable?")
        preview = {
            "kind": "hours",
            "title": "Meeting hours",
            "day": when,
            "hours": now_,
            "was": was,
            "date": date_ and self.parse_day(date_).isoformat(),
            "question": question,
            "label": f"{when}: {was} → {now_}",
            "notice": notice,
        }
        return preview, sch, send

    def set_hours(self, **args) -> str:
        """Check again, then change the schedule on cal.com. Returns what is true now."""
        preview, sch, send = self.plan_hours(**args)
        self.client.update_schedule(sch.id, **send)
        return f"Hours set: {preview['day']}, {preview['hours']}."

    def _hours(self, sch: Schedule, day: date) -> str:
        return ", ".join(self._range(a, b) for a, b in sch.hours(day)) or "not bookable"

    def _range(self, a: str | time, b: str | time) -> str:
        a, b = (_clock(x) if isinstance(x, str) else x for x in (a, b))
        t = lambda x: "midnight" if x >= time(23, 59) else datetime.combine(date.today(), x).strftime("%-I:%M %p")
        return f"{t(a)} – {t(b)}"

    def _day(self, day: date) -> str:
        return day.strftime("%a %b %-d")


def _clock(value: str) -> time:
    try:
        return time.max if value.strip() in ("24:00", "23:59") else time.fromisoformat(value.strip())
    except ValueError as e:
        raise GuardError(f"'{value}' is not a time. Use HH:MM, 24-hour.") from e


def _weekday(name: str) -> str:
    n = name.strip().lower()
    for d in WEEKDAYS:
        if d.lower().startswith(n[:3]) and len(n) >= 3:
            return d
    raise GuardError(f"'{name}' is not a weekday.")


def _days_label(days: list[str]) -> str:
    if list(days) == list(WEEKDAYS[:5]):
        return "weekday"
    if list(days) == list(WEEKDAYS[5:]):
        return "Saturday and Sunday"
    return ", ".join(days[:-1]) + (" and " if len(days) > 1 else "") + days[-1]


def _next(weekday: str) -> date:
    """A date with that weekday, only to read the weekly hours."""
    today = date.today()
    return today + timedelta(days=(WEEKDAYS.index(weekday) - today.weekday()) % 7)


def names(people: list[Attendee]) -> str:
    return ", ".join(a.name or a.email for a in people)
