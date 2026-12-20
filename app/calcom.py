"""Thin cal.com API v2 client.

Only the calls the assistant needs. Each endpoint pins its own
`cal-api-version` header, because cal.com versions endpoints separately and
falls back to an older behaviour when the header is missing.

`FakeCalClient` implements the same interface in memory, so the agent can be
run and tested without a cal.com account.
"""

from __future__ import annotations

import itertools
import time as wall
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo

import httpx

V_BOOKINGS_READ = "2026-05-01"
V_BOOKINGS_WRITE = "2026-02-25"
V_SLOTS = "2024-09-04"
V_EVENT_TYPES = "2024-06-14"
V_BOOKINGS_EDIT = "2024-08-13"  # location and guests exist only in this version
V_SCHEDULES = "2024-06-11"

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


class CalError(Exception):
    """A cal.com call failed. The message is safe to show to the model."""


class CalNotFound(CalError):
    """cal.com answered, and there is no such thing."""


class CalUnknown(CalError):
    """A write was sent but its result never arrived: it may or may not have happened."""


@dataclass
class Attendee:
    name: str
    email: str


@dataclass
class Booking:
    uid: str
    title: str
    start: datetime  # aware, UTC
    end: datetime  # aware, UTC
    status: str  # accepted | cancelled | pending | rejected ...
    attendees: list[Attendee] = field(default_factory=list)
    location: str = ""  # usually the video call link
    # Only from get_booking; the bookings cache doesn't keep these.
    description: str = ""  # notes
    event_type_id: int | None = None
    hosts: list[str] = field(default_factory=list)  # the owner's email; everyone else is a guest

    @property
    def minutes(self) -> int:
        return int((self.end - self.start).total_seconds() // 60)

    @property
    def guests(self) -> list[Attendee]:
        """The people to keep informed. Empty when only the owner is in the meeting."""
        own = {h.lower() for h in self.hosts}
        return [a for a in self.attendees if a.email.lower() not in own]


@dataclass
class EventType:
    id: int
    title: str
    length: int  # minutes


Range = tuple[datetime, datetime]  # aware, UTC


@dataclass
class Schedule:
    """When the owner can be booked, as cal.com keeps it: weekly hours, and dates that differ.

    availability: [{"days": ["Monday", ...], "startTime": "09:00", "endTime": "17:00"}]
    overrides: [{"date": "2026-12-20", "startTime": "10:00", "endTime": "12:00"}]. A date with an override
    uses only its overrides; 00:00-00:00 means not bookable that day."""
    id: int
    timezone: str
    availability: list[dict] = field(default_factory=list)
    overrides: list[dict] = field(default_factory=list)

    def hours(self, day: date) -> list[tuple[time, time]]:
        rules = [o for o in self.overrides if o.get("date") == day.isoformat()] or \
                [a for a in self.availability if WEEKDAYS[day.weekday()] in a.get("days", [])]
        out = []
        for r in rules:
            start, end = time.fromisoformat(r["startTime"]), _end_time(r["endTime"])
            if start < end:
                out.append((start, end))
        return sorted(out)

    def slots(self, day: date, length: timedelta, tz: ZoneInfo, step: timedelta = timedelta(minutes=30)) -> list[datetime]:
        """Start times on `day` (local) where a meeting of `length` fits in the hours. Aware, local."""
        out = []
        for start, end in self.hours(day):
            t, stop = datetime.combine(day, start, tz), datetime.combine(day, end, tz)
            while t + length <= stop:
                out.append(t)
                t += step
        return out


def _end_time(value: str) -> time:
    return time.max if value in ("24:00", "23:59") else time.fromisoformat(value)


def _schedule(raw: dict) -> Schedule:
    return Schedule(id=raw["id"], timezone=raw.get("timeZone") or "UTC",
                    availability=[{"days": a["days"], "startTime": a["startTime"], "endTime": a["endTime"]}
                                  for a in raw.get("availability") or []],
                    overrides=[{"date": o["date"], "startTime": o["startTime"], "endTime": o["endTime"]}
                               for o in raw.get("overrides") or []])


def default_schedule(timezone: str) -> Schedule:
    return Schedule(1, timezone, [{"days": list(WEEKDAYS[:5]), "startTime": "09:00", "endTime": "17:00"}], [])


def merge(ranges: list[Range]) -> list[Range]:
    out: list[Range] = []
    for s, e in sorted(ranges):
        if out and s <= out[-1][1]:
            out[-1] = (out[-1][0], max(e, out[-1][1]))
        else:
            out.append((s, e))
    return out


def parse_dt(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def utc_iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _booking(raw: dict) -> Booking:
    return Booking(
        uid=raw["uid"],
        title=raw.get("title") or "",
        start=parse_dt(raw["start"]),
        end=parse_dt(raw["end"]),
        status=(raw.get("status") or "").lower(),
        attendees=[
            Attendee(name=a.get("name") or "", email=a.get("email") or "")
            for a in raw.get("attendees") or []
        ],
        location=raw["location"] if isinstance(raw.get("location"), str) else "",
        description=raw["description"] if isinstance(raw.get("description"), str) else "",
        hosts=[h["email"] for h in raw.get("hosts") or [] if h.get("email")],
        event_type_id=raw.get("eventTypeId") or (raw.get("eventType") or {}).get("id"),
    )


class CalClient(Protocol):
    def event_types(self) -> list[EventType]: ...
    def list_bookings(self, after: datetime, before: datetime) -> list[Booking]: ...
    def get_booking(self, uid: str) -> Booking: ...
    def free_slots(
        self, event_type_id: int, after: datetime, before: datetime, reschedule_uid: str | None = None
    ) -> list[datetime]: ...
    def public_free(self, username: str, after: datetime, before: datetime, minutes: int) -> list[Range]: ...
    def create_booking(
        self, event_type_id: int, start: datetime, name: str, email: str, timezone: str, title: str | None
    ) -> Booking: ...
    def cancel_booking(self, uid: str, reason: str | None) -> None: ...
    def reschedule_booking(self, uid: str, start: datetime, reason: str | None) -> Booking: ...
    def set_location(self, uid: str, location: str) -> Booking: ...
    def add_guests(self, uid: str, guests: list[Attendee]) -> Booking: ...
    def schedule(self) -> Schedule: ...
    def update_schedule(self, schedule_id: int, availability: list[dict] | None = None,
                        overrides: list[dict] | None = None) -> Schedule: ...


class HttpCalClient:
    look_after = (0.5, 1.5, 3)  # seconds between looks for a write whose answer got lost

    def __init__(self, api_key: str, base_url: str, transport: httpx.BaseTransport | None = None):
        self._http = httpx.Client(
            base_url=base_url,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=20.0,
            transport=transport,
        )

    def _call(self, method: str, path: str, version: str, **kwargs) -> dict:
        try:
            resp = self._http.request(method, path, headers={"cal-api-version": version}, **kwargs)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as e:  # never sent
            raise CalError(f"cal.com is unreachable: {e.__class__.__name__}") from e
        except httpx.HTTPError as e:
            if method != "GET":
                raise CalUnknown(f"cal.com did not answer: {e.__class__.__name__}") from e
            raise CalError(f"cal.com is unreachable: {e.__class__.__name__}") from e
        if resp.status_code == 401:
            raise CalError("cal.com rejected the API key (401). It may be expired.")
        if resp.status_code == 429:
            raise CalError("cal.com rate limit hit (429). Try again in a minute.")
        if resp.status_code >= 400:
            kind = CalNotFound if resp.status_code == 404 else CalUnknown if resp.status_code >= 500 and method != "GET" else CalError
            raise kind(f"cal.com returned {resp.status_code}: {_error_text(resp)}")
        try:
            body = resp.json()
        except ValueError as e:
            raise (CalUnknown if method != "GET" else CalError)("cal.com sent an unreadable answer.") from e
        if body.get("status") == "error":
            raise CalError(f"cal.com error: {body.get('error') or body}")
        return body

    def event_types(self) -> list[EventType]:
        data = self._call("GET", "/event-types", V_EVENT_TYPES)["data"]
        # Older responses nest event types under eventTypeGroups.
        if isinstance(data, dict):
            items = [et for g in data.get("eventTypeGroups", []) for et in g.get("eventTypes", [])]
        else:
            items = data
        return [
            EventType(id=et["id"], title=et.get("title", ""), length=et.get("lengthInMinutes") or et.get("length") or 30)
            for et in items
            if not et.get("hidden")  # hidden types are private links, not for the assistant
        ]

    def list_bookings(self, after: datetime, before: datetime) -> list[Booking]:
        out: list[Booking] = []
        params: dict = {
            "afterStart": utc_iso(after),
            "beforeEnd": utc_iso(before),
            "sortStart": "asc",
            "limit": 100,
        }
        while True:
            body = self._call("GET", "/bookings", V_BOOKINGS_READ, params=params)
            out.extend(_booking(b) for b in body.get("data", []) if "uid" in b)
            page = body.get("pagination") or {}
            if not page.get("hasMore") or not page.get("nextCursor"):
                return out
            params["cursor"] = page["nextCursor"]

    def get_booking(self, uid: str) -> Booking:
        return _booking(self._call("GET", f"/bookings/{uid}", V_BOOKINGS_READ)["data"])

    def free_slots(self, event_type_id, after, before, reschedule_uid=None) -> list[datetime]:
        params = {"eventTypeId": event_type_id, "start": utc_iso(after), "end": utc_iso(before)}
        if reschedule_uid:
            params["bookingUidToReschedule"] = reschedule_uid
        return self._slots(params)

    def _slots(self, params: dict) -> list[datetime]:
        data = self._call("GET", "/slots", V_SLOTS, params=params)["data"]
        return sorted(parse_dt(s["start"] if isinstance(s, dict) else s) for day in data.values() for s in day)

    def public_free(self, username, after, before, minutes) -> list[Range]:
        """When another person can be booked, from their public cal.com page. It says free or not
        free, never what their meetings are."""
        types = [t for t in self._call("GET", "/event-types", V_EVENT_TYPES, params={"username": username})["data"]
                 if not t.get("hidden") and t.get("lengthInMinutes")]
        if not types:
            raise CalNotFound(f"cal.com/{username} has no public event types.")
        # Same length if they offer it, else their shortest one, whose slots join into longer stretches.
        et = min(types, key=lambda t: (t["lengthInMinutes"] != minutes, t["lengthInMinutes"]))
        length = timedelta(minutes=et["lengthInMinutes"])
        starts = self._slots({"username": username, "eventTypeSlug": et["slug"],
                              "start": utc_iso(after), "end": utc_iso(before)})
        return merge([(s, s + length) for s in starts])

    def create_booking(self, event_type_id, start, name, email, timezone, title) -> Booking:
        payload: dict = {
            "start": utc_iso(start),
            "eventTypeId": event_type_id,
            "attendee": {"name": name, "email": email, "timeZone": timezone},
        }
        if title:
            payload["metadata"] = {"title": title[:500]}
        return self._write("/bookings", payload, lambda: self._at(start, {email.strip().lower()}))

    def cancel_booking(self, uid, reason) -> None:
        self._write(f"/bookings/{uid}/cancel", {"cancellationReason": reason or "Cancelled by the calendar owner"},
                    lambda: b if (b := self.get_booking(uid)).status == "cancelled" else None)

    def reschedule_booking(self, uid, start, reason) -> Booking:
        payload: dict = {"start": utc_iso(start)}
        if reason:
            payload["reschedulingReason"] = reason
        # cal.com creates a new booking on reschedule; the response carries the new uid.
        def moved() -> Booking | None:
            old = self.get_booking(uid)
            return self._at(start, {a.email.lower() for a in old.attendees}) if old.status == "cancelled" else None

        return self._write(f"/bookings/{uid}/reschedule", payload, moved)

    def set_location(self, uid, location) -> Booking:
        place = ({"type": "link", "link": location} if location.lower().startswith("https://")
                 else {"type": "address", "address": location})
        return self._edit("PATCH", uid, "location", {"location": place}, lambda b: b.location == location)

    def add_guests(self, uid, guests) -> Booking:
        wanted = {g.email.lower() for g in guests}
        return self._edit("POST", uid, "guests", {"guests": [{"email": g.email, "name": g.name} for g in guests]},
                          lambda b: wanted <= {a.email.lower() for a in b.attendees})

    def schedule(self) -> Schedule:
        return _schedule(self._call("GET", "/schedules/default", V_SCHEDULES)["data"])

    def update_schedule(self, schedule_id, availability=None, overrides=None) -> Schedule:
        """Each list given replaces cal.com's whole list. Setting a schedule twice is harmless, so a lost
        answer is checked by reading it back."""
        payload = {k: v for k, v in (("availability", availability), ("overrides", overrides)) if v is not None}
        try:
            return _schedule(self._call("PATCH", f"/schedules/{schedule_id}", V_SCHEDULES, json=payload)["data"])
        except CalUnknown:
            for wait in self.look_after:
                wall.sleep(wait)
                try:
                    now = self.schedule()
                    if all(getattr(now, k) == v for k, v in payload.items()):
                        return now
                except CalError:
                    pass
            raise

    def _edit(self, method: str, uid: str, what: str, payload: dict, landed: Callable[[Booking], bool]) -> Booking:
        """Change one booking in place and read it back. A lost answer is looked up like in _write."""
        try:
            self._call(method, f"/bookings/{uid}/{what}", V_BOOKINGS_EDIT, json=payload)
            return self.get_booking(uid)
        except CalUnknown:
            for wait in self.look_after:
                wall.sleep(wait)
                try:
                    if landed(b := self.get_booking(uid)):
                        return b
                except CalError:
                    pass
            raise

    def _write(self, path: str, payload: dict, landed: Callable[[], Booking | None]) -> Booking:
        """POST once, never again. If the answer gets lost, look on cal.com for what the write should
        have done. Only if that can't be seen does CalUnknown reach the caller."""
        try:
            return _booking(self._call("POST", path, V_BOOKINGS_WRITE, json=payload)["data"])
        except CalUnknown:
            for wait in self.look_after:
                wall.sleep(wait)
                try:
                    if b := landed():
                        return b
                except CalError:
                    pass  # still no answer; look again
            raise

    def _at(self, start: datetime, emails: set[str]) -> Booking | None:
        """The active meeting that starts at `start` with one of these people."""
        return next((b for b in self.list_bookings(start, start + timedelta(days=1)) if b.start == start
                     and b.status in ("accepted", "pending") and emails & {a.email.lower() for a in b.attendees}), None)


def _error_text(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        return resp.text[:300]
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict):
        return str(err.get("message") or err)[:300]
    return str(err or body)[:300]


class FakeCalClient:
    """In-memory calendar with 30-minute slots in the hours of `self.hours` (weekdays 9:00-17:00 at first)."""

    OWNER = "owner@example.com"

    def __init__(self, timezone: str = "America/Los_Angeles", now: datetime | None = None):
        self.tz = ZoneInfo(timezone)
        self.now = (now.replace(tzinfo=UTC) if now and now.tzinfo is None else now) or datetime.now(UTC)
        self.bookings: dict[str, Booking] = {}
        self.calls: list[tuple] = []
        # Other people's public pages: username -> local busy hours, the same every weekday.
        self.people: dict[str, list[tuple[float, float]]] = {}
        self.hours = default_schedule(timezone)
        self._ids = itertools.count(1)

    def seed(self, title: str, local_start: datetime, minutes: int, attendee: Attendee) -> Booking:
        start = local_start.replace(tzinfo=self.tz).astimezone(UTC)
        b = Booking(
            uid=f"fake-{next(self._ids)}", title=title, start=start,
            end=start + timedelta(minutes=minutes), status="accepted", attendees=[attendee], hosts=[self.OWNER],
            event_type_id=next((t.id for t in self.event_types() if t.length == minutes), 0),  # 0: a type of its own
        )
        self.bookings[b.uid] = b
        return b

    def event_types(self) -> list[EventType]:
        return [EventType(id=1, title="30 min meeting", length=30), EventType(id=2, title="60 min meeting", length=60),
                EventType(id=3, title="15 min meeting", length=15)]

    def _length(self, event_type_id: int) -> int:
        return next(et.length for et in self.event_types() if et.id == event_type_id)

    def list_bookings(self, after, before) -> list[Booking]:
        return sorted(
            (b for b in self.bookings.values() if b.start >= after and b.end <= before),
            key=lambda b: b.start,
        )

    def get_booking(self, uid) -> Booking:
        if uid not in self.bookings:
            raise CalNotFound(f"cal.com returned 404: booking {uid} not found")
        return self.bookings[uid]

    def free_slots(self, event_type_id, after, before, reschedule_uid=None) -> list[datetime]:
        moving = self.bookings.get(reschedule_uid) if reschedule_uid else None
        length = moving.end - moving.start if moving else timedelta(minutes=self._length(event_type_id))
        busy = [
            (b.start, b.end) for b in self.bookings.values()
            if b.status == "accepted" and b.uid != reschedule_uid
        ]
        slots = []
        day: date = after.astimezone(self.tz).date()
        while datetime.combine(day, time(0), self.tz) < before:
            for t in self.hours.slots(day, length, self.tz):
                s, e = t.astimezone(UTC), (t + length).astimezone(UTC)
                if s >= after and s < before and s > self.now and not any(s < be and bs < e for bs, be in busy):
                    slots.append(s)
            day += timedelta(days=1)
        return slots

    def public_free(self, username, after, before, minutes) -> list[Range]:
        if username not in self.people:
            raise CalNotFound(f"cal.com/{username} has no public event types.")
        half, out = timedelta(minutes=30), []
        t = datetime.combine(after.astimezone(self.tz).date(), time(9), self.tz)
        while t < before:
            h = t.hour + t.minute / 60
            if t.weekday() < 5 and 9 <= h < 18 and not any(a <= h < b for a, b in self.people[username]):
                s = t.astimezone(UTC)
                if after <= s and s + half <= before:
                    out.append((s, s + half))
            t += half
        return merge(out)

    def create_booking(self, event_type_id, start, name, email, timezone, title) -> Booking:
        if start not in self.free_slots(event_type_id, start - timedelta(minutes=1), start + timedelta(minutes=1)):
            raise CalError("cal.com returned 400: slot no longer available")
        b = Booking(
            uid=f"fake-{next(self._ids)}", title=title or f"Meeting with {name}", start=start,
            end=start + timedelta(minutes=self._length(event_type_id)), status="accepted",
            attendees=[Attendee(name=name, email=email)], hosts=[self.OWNER], event_type_id=event_type_id,
        )
        self.bookings[b.uid] = b
        self.calls.append(("create", start, email, b.uid))
        return b

    def cancel_booking(self, uid, reason) -> None:
        b = self.get_booking(uid)
        self.calls.append(("cancel", uid))
        b.status = "cancelled"

    def reschedule_booking(self, uid, start, reason) -> Booking:
        old = self.get_booking(uid)
        if old.status == "cancelled":
            raise CalError("cal.com returned 400: cannot reschedule a cancelled booking")
        old.status = "cancelled"
        new = replace(old, uid=f"fake-{next(self._ids)}-{uuid.uuid4().hex[:4]}", start=start,
                      end=start + (old.end - old.start), status="accepted")
        self.bookings[new.uid] = new
        self.calls.append(("reschedule", uid, start, new.uid))
        return new

    def set_location(self, uid, location) -> Booking:
        self.get_booking(uid).location = location
        self.calls.append(("location", uid, location))
        return self.get_booking(uid)

    def add_guests(self, uid, guests) -> Booking:
        b = self.get_booking(uid)
        b.attendees = [*b.attendees, *guests]
        self.calls.append(("guests", uid, [g.email for g in guests]))
        return b

    def schedule(self) -> Schedule:
        return replace(self.hours, availability=[dict(a) for a in self.hours.availability],
                       overrides=[dict(o) for o in self.hours.overrides])

    def update_schedule(self, schedule_id, availability=None, overrides=None) -> Schedule:
        if schedule_id != self.hours.id:
            raise CalNotFound(f"cal.com returned 404: schedule {schedule_id} not found")
        if availability is not None:
            self.hours.availability = [dict(a) for a in availability]
        if overrides is not None:
            self.hours.overrides = [dict(o) for o in overrides]
        self.calls.append(("schedule", availability, overrides))
        return self.schedule()
