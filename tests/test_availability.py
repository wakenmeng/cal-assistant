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


def test_agent_asks_first_then_changes_the_hours(tmp_path):
    from app.config import Settings
    from app.runtime import Assistant

    model = ScriptedModel(script=[])
    bot = Assistant.from_settings(Settings(cal_api_key="", db_path=str(tmp_path / "a.db"), user_timezone=TZ),
                                  model=model)
    cal = bot.sched.client
    sunday = next(d for d in (date.today().toordinal() + i for i in range(1, 8)) if date.fromordinal(d).weekday() == 6)
    day = date.fromordinal(sunday).isoformat()
    ask = lambda id_: AIMessage("", tool_calls=[call("set_availability", {"date": day, "start_time": "10:00",  # noqa: E731
                                                                           "end_time": "12:00"}, id_)])
    model.script.extend([ask("c1"), AIMessage("Left as it is."), ask("c2"), AIMessage("Sunday is open 10 to 12.")])

    card = bot.send("t", "open sunday 10 to 12")["pending"]
    p = card["actions"][0]["preview"]
    assert p["kind"] == "hours" and p["question"].startswith("Open ") and p["hours"] == "10:00 AM – 12:00 PM"
    assert bot.decide("t", False)["reply"] == "Left as it is." and cal.hours.overrides == []

    bot.send("t", "ok do it")
    out = bot.decide("t", True)
    assert out["done"][0]["ok"] and out["done"][0]["text"].startswith("Hours set")
    assert cal.hours.overrides == [{"date": day, "startTime": "10:00", "endTime": "12:00"}]
    assert bot.sched.db.actions()[-1]["tool"] == "set_availability"
