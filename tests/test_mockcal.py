"""Contract tests: the real HTTP client (app/calcom.py) against the mock cal.com server.

Runs in-process through Starlette's test transport, so no port or network is needed. If the
client's paths, versions, payloads or parsing drift from what the mock expects, these fail.
"""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from starlette.testclient import TestClient

from app.cache import CachedCalClient
from app.calcom import CalError, HttpCalClient
from app.db import Database
from app.scheduling import GuardError, Scheduler
from mockcal.server import app, state

NOW = "2030-06-19T15:00:00Z"  # Wed 8:00 AM in Los Angeles
TZ = "America/Los_Angeles"
DAY = "2030-06-20"  # Thursday


@pytest.fixture
def mock():
    state.reset(TZ, NOW)
    tc = TestClient(app, base_url="http://mock")
    yield tc
    state.reset()


def via(tc: TestClient) -> httpx.MockTransport:
    """Route a plain httpx client's requests into the ASGI app."""
    def handle(req: httpx.Request) -> httpx.Response:
        r = tc.request(req.method, str(req.url), headers=dict(req.headers), content=req.content)
        return httpx.Response(r.status_code, headers={"content-type": r.headers.get("content-type", "")},
                              content=r.content)
    return httpx.MockTransport(handle)


@pytest.fixture
def client(mock):
    return HttpCalClient("cal_test_mock", "http://mock/v2", transport=via(mock))


@pytest.fixture
def sched(client):
    return Scheduler(client, TZ, clock=lambda: datetime.fromisoformat(NOW.replace("Z", "+00:00")))


def local(day: str, hm: str) -> datetime:
    from zoneinfo import ZoneInfo
    return datetime.fromisoformat(f"{day}T{hm}").replace(tzinfo=ZoneInfo(TZ)).astimezone(UTC)


def test_event_types_hide_private_ones(client):
    assert sorted(e.length for e in client.event_types()) == [15, 30, 60]


def test_book_list_reschedule_cancel_round_trip(client, sched):
    et = sched.event_type_for(30)
    lo, hi = local(DAY, "00:00"), local(DAY, "23:59")
    assert local(DAY, "14:00") in client.free_slots(et.id, lo, hi)

    b = client.create_booking(et.id, local(DAY, "14:00"), "Jo Park", "jo@acme.com", TZ, "Planning")
    assert b.status == "accepted" and b.minutes == 30 and b.attendees[0].email == "jo@acme.com"
    assert local(DAY, "14:00") not in client.free_slots(et.id, lo, hi)
    assert [x.uid for x in client.list_bookings(lo, hi)] == [b.uid]

    moved = client.reschedule_booking(b.uid, local(DAY, "16:00"), "conflict")
    assert moved.uid != b.uid and client.get_booking(b.uid).status == "cancelled"
    # When moving, the booking's own time counts as free.
    assert local(DAY, "16:00") in client.free_slots(et.id, lo, hi, reschedule_uid=moved.uid)

    client.cancel_booking(moved.uid, None)
    assert client.get_booking(moved.uid).status == "cancelled"
    with pytest.raises(CalError, match="already been cancelled"):
        client.cancel_booking(moved.uid, None)


def test_pagination_follows_the_cursor(client, mock):
    mock.post("/_mock/seed", json={"bookings": [
        {"start": f"2030-06-{d}T{h}:00", "name": f"P{d}{h}", "email": f"p{d}{h}@acme.com"}
        for d in (20, 21, 24, 25) for h in ("09", "10", "11", "13", "14", "15")]})
    got = client.list_bookings(local("2030-06-20", "00:00"), local("2030-06-26", "00:00"))
    assert len(got) == 24
    pages = [r for r in mock.get("/_mock/requests").json() if r["path"] == "/v2/bookings"]
    assert len(pages) == 1  # limit=100, one page
    state.faults = {}
    # Force small pages through the API directly to check the cursor contract.
    body = mock.get("/v2/bookings", params={"limit": 10}, headers={
        "Authorization": "Bearer cal_test_mock", "cal-api-version": "2026-05-01"}).json()
    assert body["pagination"]["hasMore"] and body["pagination"]["nextCursor"] == "10"


def test_cal_com_rules_are_enforced(client, sched):
    et = sched.event_type_for(30)
    with pytest.raises(CalError, match="not available"):
        client.create_booking(et.id, local(DAY, "08:00"), "Jo", "jo@acme.com", TZ, None)  # before hours
    with pytest.raises(CalError, match="not a valid email"):
        client.create_booking(et.id, local(DAY, "10:00"), "Jo", "jo@example.com", TZ, None)
    with pytest.raises(CalError, match="404"):
        client.get_booking("nope")


def test_wrong_key_and_wrong_version_are_rejected(mock):
    bad = HttpCalClient("wrong", "http://mock/v2", transport=via(mock))
    with pytest.raises(CalError, match="401"):
        bad.event_types()
    r = mock.get("/v2/slots", params={"eventTypeId": 101, "start": NOW, "end": "2030-06-21T00:00:00Z"},
                 headers={"Authorization": "Bearer cal_test_mock", "cal-api-version": "2024-06-14"})
    assert r.status_code == 400 and "cal-api-version must be 2024-09-04" in r.json()["error"]["message"]


def test_injected_faults_surface_as_readable_errors(client, mock):
    mock.post("/_mock/faults", json={"error_rate": 1.0, "error_status": 503})
    with pytest.raises(CalError, match="503"):
        client.event_types()
    mock.post("/_mock/faults", json={"rate_limit_every": 1})
    with pytest.raises(CalError, match="429"):
        client.event_types()
    mock.post("/_mock/faults", json={})
    assert client.event_types()


def test_public_page_shows_free_time_only(client):
    free = client.public_free("ava", local(DAY, "00:00"), local(DAY, "23:59"), 30)
    hours = [(s.astimezone(local(DAY, "00:00").tzinfo).hour) for s, _ in free]
    assert free and not any(local(DAY, "12:00") <= s < local(DAY, "13:00") for s, _ in free), hours


def test_scheduler_and_cache_over_http(client, sched, mock):
    """The full stack the app runs: rules + cache + real HTTP client, against the mock."""
    db = Database()
    cache = CachedCalClient(client, db, clock=sched.clock)
    s = Scheduler(cache, TZ, clock=sched.clock, db=db)
    cache.sync()
    preview = s.check_book(f"{DAY}T14:00", 30, "Jo Park", "jo@acme.com")
    assert preview["start"] == f"{DAY}T14:00"
    # Someone books 14:00 directly on cal.com; the live slot check catches it even though the
    # cache hasn't synced yet.
    mock.post("/_mock/seed", json={"bookings": [{"start": f"{DAY}T14:00", "name": "Kim", "email": "kim@acme.com"}]})
    with pytest.raises(GuardError, match="not an open slot"):
        s.check_book(f"{DAY}T14:00", 30, "Jo Park", "jo@acme.com")
    cache.sync()
    assert [b.attendees[0].name for b in s.bookings_between(s.parse_day(DAY), s.parse_day(DAY))] == ["Kim"]


def test_unreachable_server_is_a_readable_error():
    dead = HttpCalClient("k", "http://mock/v2", transport=httpx.MockTransport(
        lambda r: (_ for _ in ()).throw(httpx.ConnectError("refused"))))
    with pytest.raises(CalError, match="unreachable"):
        dead.event_types()
    assert timedelta  # keep import used


def test_demo_seed_loads_meetings_contacts_and_public_calendars():
    from mockcal.contacts import seed_contacts
    from mockcal.server import load_demo

    state.reset(now="2030-06-15T18:00:00Z")  # a Saturday: day 0 is Monday the 17th
    assert load_demo() > 1000  # a year either side
    local = [(b.start.astimezone(state.tz), b.title) for b in state.bookings.values()]
    assert (datetime(2030, 6, 17, 10, 0).strftime("%a %d %H:%M"), "Design review") in \
        {(t.strftime("%a %d %H:%M"), title) for t, title in local}  # the hand-written ones stay
    assert all(t.weekday() < 5 for t, _ in local)
    assert {"ava", "sam"} <= set(state.people)
    assert any(e.owner == "sam" for e in state.event_types)

    db = Database()
    assert seed_contacts(db) == 120 and seed_contacts(db) == 120  # idempotent
    assert len(db.list_contacts()) == 120
    assert db.get_contact("Ava Chen").cal_username == "ava"
    assert len(db.find_contacts("Alex")) == 2  # two Alexes, so the agent has to ask which
    state.reset()


def test_demo_calendar_covers_a_year_either_side_four_days_a_week():
    import json
    from datetime import date

    from mockcal.demo import DAY_END, DAY_START, plan
    from mockcal.server import DEMO_FILE

    data = json.loads(DEMO_FILE.read_text())
    today = date(2026, 12, 19)
    meetings = plan(data, today)
    assert min(m.day for m in meetings) <= today - timedelta(days=358)
    assert max(m.day for m in meetings) >= today + timedelta(days=358)
    days_by_week: dict = {}
    for m in meetings:
        days_by_week.setdefault(m.day - timedelta(days=m.day.weekday()), set()).add(m.day)
        assert m.day.weekday() < 5 and DAY_START <= m.start and m.start + m.minutes <= DAY_END
    full_weeks = [w for w in days_by_week if today - timedelta(days=358) <= w <= today + timedelta(days=358)]
    assert len(full_weeks) >= 100 and all(len(days_by_week[w]) >= 4 for w in full_weeks)
    for day in {m.day for m in meetings}:  # no two meetings overlap
        spans = sorted((m.start, m.start + m.minutes) for m in meetings if m.day == day)
        assert all(a[1] <= b[0] for a, b in zip(spans, spans[1:]))
    # The same date gets the same meetings whichever day the mock starts.
    later = {(m.day, m.start, m.title) for m in plan(data, today + timedelta(days=3)) if m.day == date(2027, 3, 3)}
    assert later == {(m.day, m.start, m.title) for m in meetings if m.day == date(2027, 3, 3)}


def test_shared_calendars_have_their_own_hours_and_meetings(client):
    """demo.json people with a cal.com page: open times follow their hours, their own meetings and the
    ones they have with the owner. People without one share nothing."""
    import json

    from mockcal.demo import their_meetings
    from mockcal.server import DEMO_FILE, load_demo

    load_demo()
    people = json.loads(DEMO_FILE.read_text())["contacts"]
    shared = [c for c in people if c.get("cal_username")]
    assert 0 < len(shared) < len(people)  # some share a calendar, some don't
    rivera = next(c for c in shared if c["name"] == "Alex Rivera")
    day = "2030-06-25"  # a Tuesday after the mock clock
    free = client.public_free(rivera["cal_username"], local(day, "00:00"), local(day, "23:59"), 30)
    busy = their_meetings(rivera["cal_username"], rivera["calendar"], datetime.fromisoformat(day).date())
    for a, b in busy:  # none of their own meetings shows as free
        s = local(day, f"{a // 60:02d}:{a % 60:02d}")
        assert not any(x <= s < y for x, y in free)
    assert all(local(day, "09:00") <= x and y <= local(day, "17:00") for x, y in free)
    # Two shared calendars don't look the same, and a day can differ from the next.
    wong = next(c for c in shared if c["name"] == "Alex Wong")
    assert free != client.public_free(wong["cal_username"], local(day, "00:00"), local(day, "23:59"), 30)
    unshared = next(c for c in people if c["name"] == "Mia Torres")
    assert "cal_username" not in unshared
