"""Changing when the owner can be booked: cal.com schedules, the rules, and the confirm flow."""

from datetime import date, datetime

import pytest
from langchain_core.messages import AIMessage

from app.calcom import V_SCHEDULES, HttpCalClient
from app.scheduling import GuardError, Scheduler
from mockcal.server import state
from tests.conftest import ScriptedModel, call
from tests.test_mockcal import NOW, TZ, mock, via  # noqa: F401 - the mock fixture

SUNDAY = "2030-06-23"


def test_opening_a_sunday_on_the_mock_makes_slots_through_the_real_client(mock):  # noqa: F811
    client = HttpCalClient("cal_test_mock", "http://mock/v2", transport=via(mock))
    sched = Scheduler(client, TZ, clock=lambda: datetime.fromisoformat(NOW))
    sunday = date.fromisoformat(SUNDAY)
    assert sched.free_slots(sunday, sunday, 30) == []
    assert client.schedule().availability[0]["days"][-1] == "Friday"

    preview, _, send = sched.plan_hours(SUNDAY, start_time="10:00", end_time="12:00")
    assert preview["kind"] == "hours" and preview["was"] == "not bookable" and preview["hours"] == "10:00 AM – 12:00 PM"
    assert send == {"overrides": [{"date": SUNDAY, "startTime": "10:00", "endTime": "12:00"}]}
    assert sched.set_hours(date_=SUNDAY, start_time="10:00", end_time="12:00").startswith("Hours set")

    starts = [s.astimezone(sched.tz).strftime("%H:%M") for s in sched.free_slots(sunday, sunday, 30)]
    assert starts == ["10:00", "10:30", "11:00", "11:30"]
    patch = next(r for r in state.requests if r["method"] == "PATCH")
    assert patch["version"] == V_SCHEDULES and patch["status"] == 200


def test_closing_a_day_and_going_back_to_usual(sched, cal):
    monday = "2030-06-17"
    sched.set_hours(date_=monday)
    assert sched.free_slots(date(2030, 6, 17), date(2030, 6, 17), 30) == []
    assert "Dates that differ: Mon Jun 17 not bookable" in sched.availability_text()
    preview = sched.plan_hours(monday, usual=True)[0]
    assert preview["question"].startswith("Go back to the usual hours on Mon Jun 17")
    sched.set_hours(date_=monday, usual=True)
    assert sched.free_slots(date(2030, 6, 17), date(2030, 6, 17), 30)
    assert cal.hours.overrides == []


def test_weekly_change_keeps_the_other_days(sched, cal):
    sched.set_hours(weekdays=["Saturday", "Sunday"], start_time="10:00", end_time="14:00")
    sched.set_hours(weekdays=["Friday"])  # no more Fridays
    days = {d for a in cal.hours.availability for d in a["days"]}
    assert days == {"Monday", "Tuesday", "Wednesday", "Thursday", "Saturday", "Sunday"}
    assert sched.free_slots(date(2030, 6, 21), date(2030, 6, 21), 30) == []  # a Friday
    assert len(sched.free_slots(date(2030, 6, 22), date(2030, 6, 22), 30)) == 8  # Saturday 10-14


@pytest.mark.parametrize("args, error", [
    ({}, "either date"),
    ({"date_": "2030-06-23", "weekdays": ["Sunday"]}, "either date"),
    ({"date_": "2030-06-23", "start_time": "10:00"}, "both start_time and end_time"),
    ({"date_": "2030-06-23", "start_time": "12:00", "end_time": "10:00"}, "after start_time"),
    ({"date_": "2025-12-31", "start_time": "10:00", "end_time": "12:00"}, "in the past"),
    ({"date_": "2030-06-23", "start_time": "10am", "end_time": "12:00"}, "not a time"),
    ({"date_": "2030-06-23"}, "already not bookable"),
    ({"weekdays": ["Funday"], "start_time": "10:00", "end_time": "12:00"}, "not a weekday"),
])
def test_bad_changes_are_refused_before_any_card(sched, args, error):
    with pytest.raises(GuardError, match=error):
        sched.plan_hours(**args)


def test_closing_a_day_says_booked_meetings_stay(sched):
    assert "3 meetings already booked that day stay" in sched.plan_hours("2030-06-17")[0]["notice"]


def test_opening_a_closed_day_and_booking_it_is_one_step(tmp_path):
    """No slots on Sunday: the agent opens the hours and books in the same turn, with no card."""
    from app.config import Settings
    from app.runtime import Assistant

    model = ScriptedModel(script=[])
    bot = Assistant.from_settings(Settings(cal_api_key="", db_path=str(tmp_path / "a.db"), user_timezone=TZ),
                                  model=model)
    cal = bot.sched.client
    sunday = next(d for d in (date.today().toordinal() + i for i in range(1, 8)) if date.fromordinal(d).weekday() == 6)
    day = date.fromordinal(sunday).isoformat()
    model.script.extend([
        AIMessage("", tool_calls=[call("set_availability", {"date": day, "start_time": "10:00", "end_time": "12:00"}, "c1")]),
        AIMessage("", tool_calls=[call("book_meeting", {"start": f"{day}T10:00", "attendee_name": "Jo",
                                                        "attendee_email": "jo@example.com"}, "c2")]),
        AIMessage("Opened Sunday 10 to 12 and booked Jo at 10."),
    ])
    out = bot.send("t", "book Jo sunday at 10, open it up")
    assert out["pending"] is None and out["reply"].startswith("Opened Sunday")
    assert [d["tool"] for d in out["done"]] == ["set_availability", "book_meeting"] and all(d["ok"] for d in out["done"])
    assert cal.hours.overrides == [{"date": day, "startTime": "10:00", "endTime": "12:00"}]
    assert [c[0] for c in cal.calls if c[0] in ("schedule", "create")] == ["schedule", "create"]
    assert [a["tool"] for a in bot.sched.db.actions()[:2]] == ["book_meeting", "set_availability"]  # newest first

def test_opening_hours_and_booking_in_the_same_step_is_split(tmp_path):
    """Calls in one step run together, so the guard sends the model back to open the hours first."""
    from app.config import Settings
    from app.runtime import Assistant

    model = ScriptedModel(script=[])
    bot = Assistant.from_settings(Settings(cal_api_key="", db_path=str(tmp_path / "a.db"), user_timezone=TZ),
                                  model=model)
    sunday = next(d for d in (date.today().toordinal() + i for i in range(1, 8)) if date.fromordinal(d).weekday() == 6)
    day = date.fromordinal(sunday).isoformat()
    hours = call("set_availability", {"date": day, "start_time": "10:00", "end_time": "12:00"}, "c1")
    book = call("book_meeting", {"start": f"{day}T10:00", "attendee_name": "Jo", "attendee_email": "jo@example.com"}, "c2")
    model.script.extend([AIMessage("", tool_calls=[hours, book]),
                         AIMessage("", tool_calls=[{**hours, "id": "c3"}]), AIMessage("", tool_calls=[{**book, "id": "c4"}]),
                         AIMessage("Done.")])
    out = bot.send("t", "book Jo sunday at 10")
    assert [d["tool"] for d in out["done"]] == ["set_availability", "book_meeting"] and all(d["ok"] for d in out["done"])
    told = [m.content for m in model.seen[1] if getattr(m, "tool_call_id", None) == "c2"]
    assert told and told[0].startswith("Not run: open the hours first")
