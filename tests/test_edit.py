"""Changes made by hand on the panel, and a meeting attached to a chat message."""

import sqlite3
from datetime import datetime, timedelta

import pytest
from langchain_core.messages import HumanMessage
from starlette.testclient import TestClient

from app.calcom import Attendee, CalError, CalUnknown, FakeCalClient, HttpCalClient
from app.db import Database
from app.scheduling import GuardError, Scheduler
from mockcal import transport
from mockcal.server import app as mock
from mockcal.server import state
from tests.conftest import TZ, ScriptedModel

NOW = datetime.fromisoformat("2030-06-17T15:00:00+00:00")  # a Monday, 8:00 AM in Los Angeles
LATER = "2030-06-18T14:00"


@pytest.fixture
def cal():
    return FakeCalClient(TZ, NOW)


@pytest.fixture
def sched(cal):
    return Scheduler(cal, TZ, clock=lambda: NOW)


@pytest.fixture
def ava(cal):
    return cal.seed("Design review", datetime(2030, 6, 18, 10), 30, Attendee("Ava", "ava@acme.com"))


def test_a_meeting_of_only_the_owner_notifies_nobody(cal, sched, ava):
    solo = cal.seed("Focus time", datetime(2030, 6, 18, 11), 60, Attendee("You", cal.OWNER))
    assert solo.guests == [] and [a.name for a in ava.guests] == ["Ava"]
    assert sched.check_reschedule(solo.uid, LATER)["notify"] == ""
    assert "Nobody else" in sched.check_cancel(solo.uid)["notice"]
    assert sched.check_cancel(ava.uid)["notice"] == "Ava will receive a cancellation email."
    out = sched.edit(solo.uid, start=LATER)
    assert out["told"] == "" and out["error"] is None and cal.get_booking(out["uid"]).minutes == 60


def test_everything_at_once_lands_on_the_moved_booking(cal, sched, ava):
    out = sched.edit(ava.uid, LATER, "Cafe Luna", [{"email": "jo@acme.com"}, {"email": "AVA@acme.com"}], "Flight")
    new = cal.get_booking(out["uid"])
    assert new.uid != ava.uid and sched.local_iso(new.start) == LATER and new.location == "Cafe Luna"
    assert [a.email for a in new.attendees] == ["ava@acme.com", "jo@acme.com"] and out["told"] == "Ava, jo"


@pytest.mark.parametrize("change", [
    {}, {"start": "2030-06-18T10:00"}, {"start": "2030-06-18T03:00"}, {"start": "2030-06-10T10:00"},
    {"guests": [{"email": "nope"}]}, {"start": LATER, "guests": [{"email": "nope"}]}, {"location": "x" * 301},
    {"guests": [{"email": f"p{i}@acme.com"} for i in range(11)]},
])
def test_nothing_is_changed_when_any_part_is_wrong(cal, sched, ava, change):
    with pytest.raises(GuardError):
        sched.edit(ava.uid, **change)
    assert cal.calls == [] and cal.get_booking(ava.uid).status == "accepted"


def test_a_failure_half_way_says_what_did_change(cal, sched, ava, monkeypatch):
    def broken(uid, location):
        raise CalError("cal.com returned 500")
    monkeypatch.setattr(cal, "set_location", broken)
    out = sched.edit(ava.uid, LATER, "Cafe Luna")
    assert "moved to" in out["text"] and "not saved" in out["error"] and cal.get_booking(out["uid"])
    with pytest.raises(CalError):  # nothing done at all is a plain failure
        sched.edit(out["uid"], location="Cafe Luna")


def test_a_lost_answer_half_way_is_not_called_a_failure(cal, sched, ava, monkeypatch):
    def lost(uid, location):
        raise CalUnknown("cal.com did not answer.")
    monkeypatch.setattr(cal, "set_location", lost)
    out = sched.edit(ava.uid, LATER, "Cafe Luna")
    assert "may or may not" in out["error"] and "not saved" not in out["error"]


def test_against_the_mock_over_http():
    state.reset(TZ, "2030-06-17T15:00:00Z")
    try:
        c = HttpCalClient("cal_test_mock", "http://mock/v2", transport=transport.via(TestClient(mock, base_url="http://mock")))
        s = Scheduler(c, TZ, clock=lambda: NOW)
        b = c.create_booking(101, s.parse_local("2030-06-18T10:00"), "Ava", "ava@acme.com", TZ, None)
        assert [a.email for a in b.guests] == ["ava@acme.com"]
        out = s.edit(b.uid, LATER, "https://meet.acme.com/x", [{"email": "jo@acme.com"}])
        got = c.get_booking(out["uid"])
        assert out["error"] is None and got.location == "https://meet.acme.com/x" and len(got.guests) == 2
        s.cancel(got.uid)
        assert c.get_booking(got.uid).status == "cancelled"
    finally:
        state.reset()


def test_old_databases_accept_the_new_action(tmp_path):
    path = str(tmp_path / "r.db")
    db = Database(path)
    db.log_action("cancel_meeting", {}, True, "kept")
    db.conn.close()
    raw = sqlite3.connect(path)  # back to what version 4 looked like
    raw.executescript("""ALTER TABLE actions RENAME TO x; DROP INDEX actions_at;
        CREATE TABLE actions (id INTEGER PRIMARY KEY, at TEXT NOT NULL, thread_id TEXT,
            tool TEXT NOT NULL CHECK (tool IN ('book_meeting', 'cancel_meeting', 'reschedule_meeting')),
            args TEXT NOT NULL, ok INTEGER NOT NULL, result TEXT NOT NULL, booking_uid TEXT);
        CREATE INDEX actions_at ON actions (at); INSERT INTO actions SELECT * FROM x; DROP TABLE x; PRAGMA user_version = 4;""")
    raw.close()
    db = Database(path)
    db.log_action("edit_meeting", {}, True, "new")
    assert [a["result"] for a in db.actions()] == ["new", "kept"]


@pytest.fixture
def web(tmp_path, monkeypatch):
    from app import server
    from app.config import Settings
    from app.runtime import Assistant
    bot = Assistant.from_settings(Settings(cal_api_key="", cal_db=None, db_path=str(tmp_path / "a.db")), model=ScriptedModel(script=[]))
    monkeypatch.setattr(server, "assistant", lambda mode=None: bot)
    return TestClient(server.app), bot


def test_the_endpoints_write_log_and_explain(web):
    http, bot = web
    solo = next(b for b in bot.sched.client.list_bookings(*span()) if b.title == "Focus time")
    r = http.post(f"/api/meeting/{solo.uid}", json={"location": "Library", "thread_id": "t"})
    assert r.status_code == 200 and r.json()["told"] == ""
    assert http.post(f"/api/meeting/{solo.uid}", json={}).status_code == 400
    assert http.post("/api/meeting/nope", json={"location": "x"}).status_code == 400
    assert http.post(f"/api/meeting/{solo.uid}/cancel", json={}).status_code == 200
    assert [(a["tool"], a["ok"]) for a in bot.sched.db.actions()][:1] == [("cancel_meeting", True)]
    assert http.post(f"/api/meeting/{solo.uid}/cancel", json={}).status_code == 400  # a second click


def test_an_attached_meeting_reaches_the_model_but_not_the_transcript(web):
    _, bot = web
    b = next(b for b in bot.sched.client.list_bookings(*span()) if b.title == "Focus time")
    m = bot._about("Reschedule this meeting", b.uid)
    assert isinstance(m, HumanMessage) and f"id={b.uid}" in m.text and "only the owner" in m.text
    assert m.additional_kwargs["said"] == "Reschedule this meeting" and m.additional_kwargs["about"]["id"] == b.uid
    assert "could not be loaded" in bot._about("x", "nope").text


def span():
    now = datetime.now().astimezone()
    return now, now + timedelta(days=14)
