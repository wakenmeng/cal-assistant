"""A local HTTP stand-in for the parts of cal.com API v2 this project uses.

Point the app at it with CAL_API_BASE=http://localhost:8099/v2 and any CAL_API_KEY listed in
MOCK_API_KEYS (default "cal_test_mock"). The real HTTP client then runs unchanged: auth
header, per-endpoint cal-api-version, response envelopes, cursor pagination, error bodies.

It follows cal.com's behaviour where it matters to the assistant:
- Every request needs `Authorization: Bearer <key>` (401 otherwise) and the cal-api-version
  the client pins for that endpoint (400 if it's missing or different, so version drift in
  the client shows up in tests).
- Slots are computed from the owner's availability schedule (weekdays 9:00-17:00 in the owner's
  zone until changed through /v2/schedules, with per-date overrides), the event length, and
  existing accepted bookings; slots in the past are never offered.
- Booking a time that isn't an open slot fails, as does an attendee email on a domain that
  can't receive mail (cal.com rejected example.com for us in live testing).
- Reschedule creates a new booking with a new uid and cancels the old one.
- Bookings are paginated with a cursor.

Test controls live under /_mock: reset, seed, freeze the clock, inject latency or errors,
and read the request log.
"""

from __future__ import annotations

import itertools
import json
import os
import random
import threading
import time as wall
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

# The versions the real client pins per endpoint (app/calcom.py).
VERSIONS = {
    "event-types": "2024-06-14",
    "slots": "2024-09-04",
    "bookings-read": "2026-05-01",
    "bookings-write": "2026-02-25",
    "bookings-edit": "2024-08-13",
    "me": "2024-06-14",
    "schedules": "2024-06-11",
}
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
UNDELIVERABLE_DOMAINS = ("example.com", "example.org", "example.net", "test", "invalid", "localhost")


def iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def parse(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).astimezone(UTC)


@dataclass
class EventType:
    id: int
    slug: str
    title: str
    length: int
    owner: str
    hidden: bool = False

    def json(self) -> dict:
        return {"id": self.id, "slug": self.slug, "title": self.title, "lengthInMinutes": self.length,
                "hidden": self.hidden, "ownerId": 1 if self.owner == "owner" else 2}


@dataclass
class Booking:
    uid: str
    event_type: EventType
    start: datetime
    end: datetime
    attendees: list[dict]
    title: str
    status: str = "accepted"
    created: datetime = field(default_factory=lambda: datetime.now(UTC))
    cancellation_reason: str | None = None
    rescheduled_from: str | None = None
    rescheduled_to: str | None = None
    metadata: dict = field(default_factory=dict)
    location: str | None = None

    def json(self) -> dict:
        return {
            "id": abs(hash(self.uid)) % 10_000_000, "uid": self.uid, "title": self.title, "status": self.status,
            "start": iso(self.start), "end": iso(self.end), "duration": self.event_type.length,
            "eventTypeId": self.event_type.id, "eventType": {"id": self.event_type.id, "slug": self.event_type.slug},
            "attendees": self.attendees, "hosts": [{"id": 1, "name": "Mock Owner", "email": "owner@mock.cal"}],
            "location": self.location or f"https://app.cal.com/video/{self.uid}", "metadata": self.metadata,
            "cancellationReason": self.cancellation_reason, "rescheduledFromUid": self.rescheduled_from,
            "rescheduledToUid": self.rescheduled_to, "createdAt": iso(self.created),
        }


class State:
    def __init__(self):
        self.lock = threading.RLock()
        self.reset()

    def reset(self, timezone: str | None = None, now: str | None = None) -> None:
        with self.lock:
            self.tz = ZoneInfo(timezone or os.environ.get("MOCK_TIMEZONE", "America/Los_Angeles"))
            frozen = now or os.environ.get("MOCK_NOW")
            self.frozen_now = parse(frozen) if frozen else None
            self.keys = set(os.environ.get("MOCK_API_KEYS", "cal_test_mock").split(","))
            self.ids = itertools.count(1)
            self.event_types = [
                EventType(101, "30min", "30 min meeting", 30, "owner"),
                EventType(102, "15min", "15 min meeting", 15, "owner"),
                EventType(103, "60min", "60 min meeting", 60, "owner"),
                EventType(104, "secret", "Secret meeting", 15, "owner", hidden=True),
                EventType(201, "30min", "Intro call", 30, "ava"),
            ]
            # Other people with a public page: username -> busy local hours on weekdays, or (demo.json)
            # {"email", "calendar"}: their own hours, with their meetings generated per day. Either way
            # their meetings stay private; /v2/slots shows only when they are open.
            self.people: dict[str, Any] = {"ava": [(12.0, 13.0), (15.0, 16.5)]}
            self.bookings: dict[str, Booking] = {}
            # The owner's default availability schedule, as /v2/schedules returns it.
            self.schedule = {"id": 1, "ownerId": 1, "name": "Working hours", "isDefault": True,
                             "timeZone": str(self.tz), "overrides": [],
                             "availability": [{"days": list(WEEKDAYS[:5]), "startTime": "09:00", "endTime": "17:00"}]}
            self.faults: dict[str, Any] = {}
            self.requests: list[dict] = []

    def now(self) -> datetime:
        return self.frozen_now or datetime.now(UTC)

    def new_uid(self) -> str:
        return f"mock{next(self.ids):05d}"

    def event_type(self, id_: int) -> EventType | None:
        return next((e for e in self.event_types if e.id == id_ and e.owner == "owner"), None)

    def hours(self, day: date, owner: bool = True, person: Any = None) -> list[tuple[time, time]]:
        """Bookable local hours on `day`. Other people keep weekdays 9-17 unless demo.json gives their own."""
        if not owner:
            if isinstance(person, dict):
                from mockcal.demo import their_hours
                h = their_hours(person["calendar"], day)
                return [(time(h[0] // 60, h[0] % 60), time(h[1] // 60, h[1] % 60))] if h else []
            return [(time(9), time(17))] if day.weekday() < 5 else []
        sch = self.schedule
        rules = [o for o in sch["overrides"] if o["date"] == day.isoformat()] or \
                [a for a in sch["availability"] if WEEKDAYS[day.weekday()] in a["days"]]
        out = []
        for r in rules:
            a, b = time.fromisoformat(r["startTime"]), (time.max if r["endTime"] in ("23:59", "24:00")
                                                        else time.fromisoformat(r["endTime"]))
            if a < b:
                out.append((a, b))
        return sorted(out)

    def slots(self, et: EventType, after: datetime, before: datetime, ignore: str | None = None,
              busy_hours: Any = None) -> list[datetime]:
        length = timedelta(minutes=et.length)
        person = busy_hours if isinstance(busy_hours, dict) else None
        if person:  # they are busy in their own meetings and in the ones they have with the owner
            from mockcal.demo import their_meetings
            mine = person["email"].lower()
            busy = [(b.start, b.end) for b in self.bookings.values() if b.status == "accepted" and b.uid != ignore
                    and any(a.get("email", "").lower() == mine for a in b.attendees)]
            busy_hours = None
        else:
            busy = [(b.start, b.end) for b in self.bookings.values()
                    if b.status == "accepted" and b.uid != ignore and et.owner == "owner"]
        out, day = [], after.astimezone(self.tz).date()
        while datetime.combine(day, time(0), self.tz) < before:
            if person:
                midnight = datetime.combine(day, time(0), self.tz)
                busy += [((midnight + timedelta(minutes=a)).astimezone(UTC), (midnight + timedelta(minutes=b)).astimezone(UTC))
                         for a, b in their_meetings(et.owner, person["calendar"], day)]
            for open_, close in self.hours(day, et.owner == "owner", person):
                t = datetime.combine(day, open_, self.tz)
                while t + length <= datetime.combine(day, close, self.tz):
                    s, e = t.astimezone(UTC), (t + length).astimezone(UTC)
                    h = t.hour + t.minute / 60
                    blocked = any(s < be and bs < e for bs, be in busy) or any(
                        a <= h < b for a, b in (busy_hours or []))
                    if after <= s < before and s > self.now() and not blocked:
                        out.append(s)
                    t += timedelta(minutes=min(et.length, 30))
            day += timedelta(days=1)
        return out


state = State()
app = FastAPI(title="Mock cal.com API v2")


def ok(data: Any, **extra) -> JSONResponse:
    return JSONResponse({"status": "success", "data": data, **extra})


def fail(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"status": "error", "timestamp": iso(datetime.now(UTC)),
                         "path": "", "error": {"code": code, "message": message}}, status_code=status)


@app.middleware("http")
async def gate(request: Request, call_next):
    """Auth, version pinning, fault injection and the request log, for every /v2 call."""
    path = request.url.path
    if not path.startswith("/v2/"):
        return await call_next(request)
    t0 = wall.perf_counter()
    f = state.faults
    response = None
    if f.get("latency_ms"):
        wall.sleep(f["latency_ms"] / 1000)
    auth = request.headers.get("authorization", "")
    if not auth.startswith("Bearer ") or auth[7:] not in state.keys:
        response = fail(401, "UNAUTHORIZED", "Invalid API key")
    elif f.get("error_rate") and random.random() < f["error_rate"]:
        response = fail(int(f.get("error_status", 500)), "INJECTED", "Injected failure")
    elif f.get("rate_limit_every") and (len(state.requests) + 1) % int(f["rate_limit_every"]) == 0:
        response = fail(429, "TOO_MANY_REQUESTS", "Rate limit exceeded")
    else:
        want = _expected_version(request.method, path)
        got = request.headers.get("cal-api-version")
        if want and got != want:
            response = fail(400, "BAD_REQUEST", f"cal-api-version must be {want} for {request.method} {path}, got {got}")
    if response is None:
        response = await call_next(request)
    with state.lock:
        state.requests.append({"method": request.method, "path": path, "query": str(request.url.query),
                               "version": request.headers.get("cal-api-version"), "status": response.status_code,
                               "ms": round((wall.perf_counter() - t0) * 1000, 1)})
        del state.requests[:-1000]
    return response


def _expected_version(method: str, path: str) -> str | None:
    if path.startswith("/v2/event-types"):
        return VERSIONS["event-types"]
    if path.startswith("/v2/slots"):
        return VERSIONS["slots"]
    if path.startswith("/v2/bookings") and path.endswith(("/location", "/guests")):
        return VERSIONS["bookings-edit"]
    if path.startswith("/v2/bookings"):
        return VERSIONS["bookings-write" if method == "POST" else "bookings-read"]
    if path.startswith("/v2/schedules"):
        return VERSIONS["schedules"]
    if path.startswith("/v2/me"):
        return None  # cal.com accepts /me without a version
    return None


# ---------- cal.com v2 endpoints ----------

@app.get("/v2/me")
def me():
    return ok({"id": 1, "username": "owner", "email": "owner@mock.cal", "name": "Mock Owner",
               "timeZone": str(state.tz), "weekStart": "Monday"})


@app.get("/v2/event-types")
def event_types(username: str | None = None):
    owner = username or "owner"
    if username and username not in state.people:
        return ok([])
    return ok([e.json() for e in state.event_types if e.owner == owner])


@app.get("/v2/slots")
def slots(start: str, end: str, eventTypeId: int | None = None, username: str | None = None,
          eventTypeSlug: str | None = None, bookingUidToReschedule: str | None = None, timeZone: str = "UTC"):
    with state.lock:
        if eventTypeId is not None:
            et = state.event_type(eventTypeId)
            busy_hours = None
        elif username and eventTypeSlug:
            et = next((e for e in state.event_types if e.owner == username and e.slug == eventTypeSlug), None)
            busy_hours = state.people.get(username)
        else:
            return fail(400, "BAD_REQUEST", "Provide eventTypeId, or username and eventTypeSlug")
        if et is None:
            return fail(404, "NOT_FOUND", "Event type not found")
        lo, hi = parse(start), parse(end)
        if hi <= lo:
            return fail(400, "BAD_REQUEST", "end must be after start")
        found = state.slots(et, lo, hi, bookingUidToReschedule, busy_hours)
    zone = ZoneInfo(timeZone)
    by_day: dict[str, list[dict]] = {}
    for s in found:
        by_day.setdefault(s.astimezone(zone).date().isoformat(), []).append({"start": s.astimezone(zone).isoformat()})
    return ok(by_day)


@app.get("/v2/bookings")
def list_bookings(afterStart: str | None = None, beforeEnd: str | None = None, status: str | None = None,
                  sortStart: str = "asc", limit: int = 100, cursor: str | None = None):
    with state.lock:
        items = list(state.bookings.values())
    if afterStart:
        items = [b for b in items if b.start >= parse(afterStart)]
    if beforeEnd:
        items = [b for b in items if b.end <= parse(beforeEnd)]
    if status:
        wanted = {s.strip().lower() for s in status.split(",")}
        items = [b for b in items if b.status in wanted or ("upcoming" in wanted and b.status == "accepted")]
    items.sort(key=lambda b: (b.start, b.uid), reverse=sortStart == "desc")
    limit = max(1, min(limit, 250))
    offset = int(cursor) if cursor and cursor.isdigit() else 0
    page = items[offset:offset + limit]
    more = offset + limit < len(items)
    return ok([b.json() for b in page], pagination={
        "totalItems": len(items), "itemsPerPage": limit, "hasMore": more,
        "nextCursor": str(offset + limit) if more else None})


@app.get("/v2/bookings/{uid}")
def get_booking(uid: str):
    b = state.bookings.get(uid)
    return ok(b.json()) if b else fail(404, "NOT_FOUND", f"Booking with uid={uid} was not found in the database")


@app.post("/v2/bookings")
async def create_booking(request: Request):
    body = await request.json()
    attendee = body.get("attendee") or {}
    email = (attendee.get("email") or "").strip().lower()
    if not body.get("start") or not body.get("eventTypeId") or not attendee.get("name") or "@" not in email:
        return fail(400, "BAD_REQUEST", "start, eventTypeId, attendee.name and attendee.email are required")
    if email.split("@", 1)[1].endswith(UNDELIVERABLE_DOMAINS):
        return fail(400, "BAD_REQUEST", f"Attendee email {email} is not a valid email address")
    with state.lock:
        et = state.event_type(int(body["eventTypeId"]))
        if et is None:
            return fail(404, "NOT_FOUND", "Event type not found")
        start = parse(body["start"])
        if start not in state.slots(et, start - timedelta(minutes=1), start + timedelta(minutes=1)):
            return fail(400, "BAD_REQUEST", "User either already has booking at this time or is not available")
        b = Booking(state.new_uid(), et, start, start + timedelta(minutes=et.length),
                    [{"name": attendee["name"], "email": attendee["email"],
                      "timeZone": attendee.get("timeZone", "UTC"), "language": "en", "absent": False}],
                    title=f"{et.title} between Mock Owner and {attendee['name']}",
                    metadata=body.get("metadata") or {})
        state.bookings[b.uid] = b
    return JSONResponse({"status": "success", "data": b.json()}, status_code=201)


@app.post("/v2/bookings/{uid}/cancel")
async def cancel_booking(uid: str, request: Request):
    body = await request.json() if await request.body() else {}
    with state.lock:
        b = state.bookings.get(uid)
        if b is None:
            return fail(404, "NOT_FOUND", f"Booking with uid={uid} was not found in the database")
        if b.status == "cancelled":
            return fail(400, "BAD_REQUEST", "This booking has already been cancelled.")
        b.status, b.cancellation_reason = "cancelled", body.get("cancellationReason")
    return ok(b.json())


@app.post("/v2/bookings/{uid}/reschedule")
async def reschedule_booking(uid: str, request: Request):
    body = await request.json()
    with state.lock:
        old = state.bookings.get(uid)
        if old is None:
            return fail(404, "NOT_FOUND", f"Booking with uid={uid} was not found in the database")
        if old.status != "accepted":
            return fail(400, "BAD_REQUEST", "Can't reschedule a booking that is not active")
        start = parse(body["start"])
        if start not in state.slots(old.event_type, start - timedelta(minutes=1), start + timedelta(minutes=1), uid):
            return fail(400, "BAD_REQUEST", "User either already has booking at this time or is not available")
        new = Booking(state.new_uid(), old.event_type, start, start + timedelta(minutes=old.event_type.length),
                      old.attendees, old.title, rescheduled_from=uid, metadata=old.metadata, location=old.location)
        old.status, old.rescheduled_to = "cancelled", new.uid
        old.cancellation_reason = body.get("reschedulingReason") or "Rescheduled"
        state.bookings[new.uid] = new
    return JSONResponse({"status": "success", "data": new.json()}, status_code=201)


@app.patch("/v2/bookings/{uid}/location")
async def update_location(uid: str, request: Request):
    place = (await request.json()).get("location") or {}
    value = place.get({"address": "address", "link": "link"}.get(place.get("type"), ""))
    if not value:
        return fail(400, "BAD_REQUEST", "location must be an address or a link")
    with state.lock:
        b = state.bookings.get(uid)
        if b is None or b.status != "accepted":
            return fail(404, "NOT_FOUND", f"Booking with uid={uid} was not found in the database")
        b.location = value
    return ok(b.json())


@app.get("/v2/schedules/default")
def get_schedule():
    with state.lock:
        return ok(json.loads(json.dumps(state.schedule)))


@app.patch("/v2/schedules/{schedule_id}")
async def update_schedule(schedule_id: int, request: Request):
    """Each list sent replaces the stored one, like cal.com."""
    body = await request.json()
    if schedule_id != state.schedule["id"]:
        return fail(404, "NOT_FOUND", f"Schedule with id={schedule_id} not found")
    for a in body.get("availability") or []:
        if not a.get("days") or any(d not in WEEKDAYS for d in a["days"]):
            return fail(400, "BAD_REQUEST", "availability.days must be weekday names")
    for o in body.get("overrides") or []:
        try:
            date.fromisoformat(o["date"])
        except (KeyError, ValueError):
            return fail(400, "BAD_REQUEST", "overrides.date must be YYYY-MM-DD")
    for r in [*(body.get("availability") or []), *(body.get("overrides") or [])]:
        try:
            time.fromisoformat(r["startTime"]), time.fromisoformat(r["endTime"].replace("24:00", "23:59"))
        except (KeyError, ValueError):
            return fail(400, "BAD_REQUEST", "startTime and endTime must be HH:MM")
    with state.lock:
        for key in ("availability", "overrides", "timeZone", "name"):
            if key in body:
                state.schedule[key] = body[key]
        return ok(json.loads(json.dumps(state.schedule)))


@app.post("/v2/bookings/{uid}/guests")
async def add_guests(uid: str, request: Request):
    guests = (await request.json()).get("guests") or []
    if not guests or any("@" not in (g.get("email") or "") for g in guests):
        return fail(400, "BAD_REQUEST", "guests must each have an email")
    with state.lock:
        b = state.bookings.get(uid)
        if b is None or b.status != "accepted":
            return fail(404, "NOT_FOUND", f"Booking with uid={uid} was not found in the database")
        have = {a["email"].lower() for a in b.attendees}
        new = [{"name": g.get("name") or g["email"], "email": g["email"], "timeZone": str(state.tz)} for g in guests]
        if any(g["email"].lower() in have for g in new):
            return fail(400, "BAD_REQUEST", "Can't add a guest who is already in the booking")
        b.attendees = [*b.attendees, *new]  # a new list: rescheduled bookings share the old one
    return ok(b.json())


# ---------- test controls (not part of cal.com) ----------

DEMO_FILE = Path(__file__).with_name("demo.json")


def load_demo(path: Path = DEMO_FILE) -> int:
    """Add the test calendar from demo.json: the public calendars, the hand-written meetings near
    today and a generated year either side (mockcal/demo.py). Returns how many meetings."""
    data = json.loads(path.read_text())
    with state.lock:
        people = {user: [tuple(b) for b in busy] for user, busy in data.get("public_calendars", {}).items()}
        people |= {c["cal_username"]: {"email": c["email"], "calendar": c.get("calendar", {})}
                   for c in data["contacts"] if c.get("cal_username")}
        for i, (user, person) in enumerate(sorted(people.items())):
            state.people[user] = person
            if not any(e.owner == user for e in state.event_types):
                state.event_types.append(EventType(211 + i, "30min", "Intro call", 30, user))
        from mockcal.demo import plan
        added = 0
        for m in plan(data, state.now().astimezone(state.tz).date()):
            start = datetime.combine(m.day, time(m.start // 60, m.start % 60), state.tz).astimezone(UTC)
            et = next(e for e in state.event_types if e.owner == "owner" and e.length == m.minutes)
            b = Booking(state.new_uid(), et, start, start + timedelta(minutes=et.length),
                        [{"name": m.name, "email": m.email, "timeZone": str(state.tz)}], title=m.title)
            state.bookings[b.uid] = b
            added += 1
    return added


@app.post("/_mock/reset")
async def reset(request: Request):
    """Clear everything. {"seed": "demo"} then loads demo.json again."""
    body = await request.json() if await request.body() else {}
    state.reset(body.get("timezone"), body.get("now"))
    seeded = load_demo() if body.get("seed") == "demo" else 0
    return {"ok": True, "now": iso(state.now()), "timezone": str(state.tz), "seeded": seeded}


@app.post("/_mock/seed")
async def seed(request: Request):
    """Add bookings directly, as if made elsewhere. Body: {"bookings": [{"start", "minutes",
    "name", "email", "title"?}]}, start in the owner's local time unless it has an offset."""
    body = await request.json()
    made = []
    with state.lock:
        for item in body.get("bookings", []):
            start = datetime.fromisoformat(item["start"])
            start = (start if start.tzinfo else start.replace(tzinfo=state.tz)).astimezone(UTC)
            et = next(e for e in state.event_types if e.owner == "owner" and e.length == item.get("minutes", 30))
            b = Booking(state.new_uid(), et, start, start + timedelta(minutes=et.length),
                        [{"name": item["name"], "email": item["email"], "timeZone": str(state.tz)}],
                        title=item.get("title") or f"{et.title} between Mock Owner and {item['name']}")
            state.bookings[b.uid] = b
            made.append(b.uid)
    return {"ok": True, "uids": made}


@app.post("/_mock/faults")
async def faults(request: Request):
    """{"latency_ms": 800, "error_rate": 0.2, "error_status": 503, "rate_limit_every": 5}; {} clears."""
    state.faults = await request.json()
    return {"ok": True, "faults": state.faults}


@app.get("/_mock/requests")
def requests_log(limit: int = 100):
    return state.requests[-limit:]


@app.get("/_mock/state")
def dump():
    return {"now": iso(state.now()), "timezone": str(state.tz), "faults": state.faults,
            "bookings": [b.json() for b in sorted(state.bookings.values(), key=lambda b: b.start)]}


@app.get("/health")
def health():
    return {"ok": True}
