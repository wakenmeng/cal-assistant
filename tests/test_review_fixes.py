"""Cases where the assistant could say something untrue: cut-off lists, lost answers, outages, races."""

from datetime import datetime, timedelta

import httpx
import pytest
from starlette.testclient import TestClient

from app.agent import MAX_SLOTS, build_tools
from app.cache import CachedCalClient
from app.calcom import CalError, CalUnknown, HttpCalClient
from app.db import Database
from app.display import Display
from app.scheduling import GuardError, Scheduler
from mockcal import transport
from mockcal.server import Booking, EventType, app, state
from tests.conftest import DAY, TZ

NOW = "2030-06-17T15:00:00Z"  # a Monday, 8:00 AM in Los Angeles
LA = "America/Los_Angeles"
TUE = "2030-06-18"


def at(day: str, hour: int) -> datetime:
    return datetime.fromisoformat(f"{day}T{hour + 7:02}:00+00:00")  # LA summer time


class Flaky:
    """The mock cal.com, able to lose the answer of a write it carried out, or to drop the write."""

    def __init__(self):
        self.lose_answer = self.drop_write = False
        self.posts = 0
        self.inner = transport.via(TestClient(app, base_url="http://mock"))

    def __call__(self, req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            self.posts += 1
            if not self.drop_write:
                r = self.inner.handle_request(req)
            if self.drop_write or self.lose_answer:
                raise httpx.ReadTimeout("slow")
            return r
        return self.inner.handle_request(req)


@pytest.fixture
def net():
    state.reset(LA, NOW)
    yield Flaky()
    state.reset()


@pytest.fixture
def client(net, monkeypatch):
    monkeypatch.setattr(HttpCalClient, "look_after", (0, 0))
    return HttpCalClient("cal_test_mock", "http://mock/v2", transport=httpx.MockTransport(net))


@pytest.fixture
def sched(client):
    return Scheduler(client, LA, clock=lambda: datetime.fromisoformat(NOW))


def tool(sched, name):
    return next(t for t in build_tools(sched) if t.name == name)


# ---------- every open time reaches the model ----------

def test_a_whole_week_of_slots_is_listed(sched):
    out = tool(sched, "find_free_slots").invoke({"start_date": DAY, "end_date": "2030-06-21"})
    assert "2030-06-21 (Fri): 09:00, 09:30" in out and out.rstrip().endswith("16:30")
    assert out.count(":00") + out.count(":30") == len(sched.free_slots(sched.parse_day(DAY), sched.parse_day("2030-06-21"), 30))
    assert "NOT COMPLETE" not in out


def test_too_many_slots_says_what_is_missing(sched):
    out = tool(sched, "find_free_slots").invoke({"start_date": DAY, "end_date": "2030-07-17", "duration_minutes": 15})
    assert "NOT COMPLETE" in out and out.count(":") < MAX_SLOTS + 60


# ---------- a write whose answer got lost ----------

def test_lost_answers_are_looked_up(net, client):
    net.lose_answer = True
    b = client.create_booking(101, at(TUE, 10), "Jo", "Jo@acme.com", LA, None)
    assert b.start == at(TUE, 10)
    moved = client.reschedule_booking(b.uid, at(TUE, 14), None)
    assert moved.uid != b.uid and moved.start == at(TUE, 14)
    client.cancel_booking(moved.uid, None)
    assert {x.status for x in state.bookings.values()} == {"cancelled"}
    assert net.posts == 3  # each write was sent once


def test_a_write_that_never_shows_up_is_unknown_not_failed(net, client):
    b = client.create_booking(101, at(TUE, 10), "Jo", "jo@acme.com", LA, None)
    net.drop_write = True
    for write in (lambda: client.create_booking(101, at(TUE, 11), "Jo", "jo@acme.com", LA, None),
                  lambda: client.reschedule_booking(b.uid, at(TUE, 14), None),
                  lambda: client.cancel_booking(b.uid, None)):
        with pytest.raises(CalUnknown):
            write()
    assert net.posts == 4


def test_a_request_that_was_never_sent_has_failed(client):
    def refuse(req):
        raise httpx.ConnectError("refused")
    c = HttpCalClient("k", "http://mock/v2", transport=httpx.MockTransport(refuse))
    with pytest.raises(CalError) as e:
        c.create_booking(101, at(TUE, 10), "Jo", "jo@acme.com", LA, None)
    assert not isinstance(e.value, CalUnknown)


def test_the_agent_is_told_the_result_is_unknown(net, sched):
    import json

    from langchain_core.messages import AIMessage
    from langgraph.checkpoint.memory import InMemorySaver

    from app.agent import build_agent
    from app.runtime import Assistant
    from tests.conftest import ScriptedModel, call
    args = {"start": f"{TUE}T10:00", "attendee_name": "Jo", "attendee_email": "jo@acme.com"}
    model = ScriptedModel(script=[AIMessage("", tool_calls=[call("book_meeting", args, "1")]), AIMessage("Not sure.")])
    bot = Assistant(sched, build_agent(sched, model, checkpointer=InMemorySaver()))
    assert bot.send("t", "book it")["pending"]
    net.drop_write = True
    out = bot.decide("t", True)
    assert out["done"][0]["ok"] is False and out["done"][0]["text"].startswith("Unknown result")
    assert "Not booked" not in json.dumps(out["done"])


# ---------- someone else's calendar ----------

def test_an_unreadable_calendar_is_not_called_unshared(sched, monkeypatch):
    sched.db.upsert_contact("Ava Chen", "ava@acme.com", cal_username="ava")
    ask = {"person": "Ava Chen", "start_date": TUE, "end_date": TUE}
    assert "Open for both" in tool(sched, "find_common_slots").invoke(ask)

    def down(*a):
        raise CalError("cal.com rate limit hit (429)")
    monkeypatch.setattr(sched.client, "public_free", down)
    out = tool(sched, "find_common_slots").invoke(ask)
    assert "could not read" in out and "shares no calendar" not in out
    p = Display(sched).compare("Ava Chen", TUE)["data"]["person"]
    assert (p["shared"], p["unread"]) == (False, True)


def test_a_past_day_still_counts_as_shared(sched):
    sched.db.upsert_contact("Ava Chen", "ava@acme.com", cal_username="ava")
    d = Display(sched).compare("Ava Chen", "2030-06-14")["data"]
    assert d["person"]["shared"] is True and d["open"] == [] and d["busy"] == []


# ---------- the bookings cache ----------

def test_a_sync_does_not_undo_a_write_made_while_it_ran(sched, client):
    cache = CachedCalClient(client, Database(), clock=lambda: datetime.fromisoformat(NOW))
    old = cache.create_booking(101, at(TUE, 9), "Sam", "sam@acme.com", LA, None)
    cache.sync()
    real, made = client.list_bookings, []

    def slow(*a):
        items = real(*a)  # cal.com has answered, then the user's own changes land
        if not made:
            made.append(cache.create_booking(101, at(TUE, 10), "Jo", "jo@acme.com", LA, None))
            cache.cancel_booking(old.uid, None)
        return items
    client.list_bookings = slow
    cache.sync()
    rows = {b.uid: b.status for b in cache._query(at(TUE, 0), at(TUE, 16))}
    assert rows == {made[0].uid: "accepted", old.uid: "cancelled"}
    cache.sync()  # and the next sync still removes what cal.com no longer has
    del state.bookings[made[0].uid]
    cache.sync()
    assert made[0].uid not in {b.uid for b in cache._query(at(TUE, 0), at(TUE, 16))}


# ---------- moving ----------

def test_a_meeting_of_an_unlisted_type_can_be_moved(sched):
    et = EventType(105, "workshop", "Workshop", 90, "owner", hidden=True)
    state.event_types.append(et)
    state.bookings["w"] = Booking("w", et, at(TUE, 10), at(TUE, 10) + timedelta(minutes=90),
                                  [{"name": "Mary", "email": "mary@acme.com"}], title="Roadmap workshop")
    assert sched.check_reschedule("w", f"{TUE}T14:00")["end"] == f"{TUE}T15:30"
    with pytest.raises(GuardError, match="Open 90-minute slots"):
        sched.check_reschedule("w", f"{TUE}T16:00")  # would end after hours
    assert at(TUE, 14) in sched.free_slots(sched.parse_day(TUE), sched.parse_day(TUE), 90, "w")


def test_the_demo_workshop_can_be_moved(cal):
    from app.calcom import Attendee
    b = cal.seed("Roadmap workshop", datetime(2030, 6, 18, 10, 0), 90, Attendee("Mary", "mary@example.com"))
    s = Scheduler(cal, TZ)
    assert s.check_reschedule(b.uid, f"{TUE}T14:00")["end"] == f"{TUE}T15:30"


# ---------- outages ----------

def test_an_outage_is_not_a_missing_meeting(client, sched):
    b = client.create_booking(101, at(TUE, 10), "Jo", "jo@acme.com", LA, None)
    with pytest.raises(GuardError, match="not found"):
        sched.check_cancel("nope")
    state.faults = {"error_rate": 1, "error_status": 503}
    for look in (lambda: sched.check_cancel(b.uid), lambda: Display(sched).meeting(b.uid)):
        with pytest.raises(CalError, match="503"):
            look()
