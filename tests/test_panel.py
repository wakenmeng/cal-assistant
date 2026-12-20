"""The panel: scenes built in code, sent as a side effect of the tools."""

import sqlite3

import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from app.agent import build_agent, build_tools
from app.calcom import CalError
from app.db import Database
from app.display import Display
from app.runtime import Assistant
from app.scheduling import GuardError
from tests.conftest import DAY, ScriptedModel, call


@pytest.fixture
def marys(sched, cal):
    db = sched.db
    db.upsert_contact("Mary Chen", "mary.chen@example.com", "Product lead", phone="555-0132", cal_username="marychen")
    db.upsert_contact("Mary Okafor", "mary.o@example.com")
    cal.people = {"marychen": [(9, 10.5), (14, 16)]}
    return sched


def run(sched, *script):
    bot = Assistant(sched, build_agent(sched, ScriptedModel(script=list(script)), checkpointer=InMemorySaver()))
    scenes = []
    return bot, scenes, bot.send("t", "hi", on_scene=scenes.append)


def test_tools_send_the_scene_and_history_keeps_it(sched):
    bot, scenes, _ = run(sched, AIMessage("", tool_calls=[call("list_events", {"start_date": DAY, "end_date": DAY}, "1")]),
                         AIMessage("Three meetings."))
    assert [s["name"] for s in scenes] == ["day"] and len(scenes[0]["data"]["events"]) == 3
    assert bot.history("t")["scene"] == {"name": "day", "params": {"date": DAY}}


def test_several_matches_show_cards_one_match_does_not(marys):
    _, scenes, _ = run(marys, AIMessage("", tool_calls=[call("lookup_contact", {"name": "mary"}, "1")]), AIMessage("Which?"))
    assert [p["name"] for p in scenes[0]["data"]["people"]] == ["Mary Okafor", "Mary Chen"] or len(scenes[0]["data"]["people"]) == 2
    _, scenes, _ = run(marys, AIMessage("", tool_calls=[call("lookup_contact", {"name": "Mary Chen"}, "1")]), AIMessage("ok"))
    assert scenes == []


def test_compare_only_offers_times_both_have(marys):
    s = Display(marys).compare("mary.chen@example.com", DAY, 60)
    starts = [x[11:] for x in s["data"]["open"]]
    # Owner is busy 9, 13 and 15; Mary until 10:30 and 14-16.
    assert starts == ["10:30", "11:00", "11:30", "12:00", "16:00"]
    assert [(b["start"][11:], b["end"][11:]) for b in s["data"]["busy"]] == [("09:00", "10:30"), ("14:00", "16:00")]


def test_compare_without_a_shared_calendar_says_so(marys):
    text = {t.name: t for t in build_tools(marys)}["find_common_slots"].invoke(
        {"person": "Mary Okafor", "start_date": DAY, "end_date": DAY})
    assert "shares no calendar" in text
    assert Display(marys).compare("Mary Okafor", DAY)["data"]["person"]["shared"] is False


def test_ambiguous_name_is_refused(marys):
    with pytest.raises(GuardError, match="Several people"):
        Display(marys).one_contact("mary")


def test_a_broken_scene_does_not_break_the_tool(sched, monkeypatch):
    def boom(*a, **k):
        raise CalError("down")
    monkeypatch.setattr(Display, "day", boom)
    _, scenes, out = run(sched, AIMessage("", tool_calls=[call("list_events", {"start_date": DAY, "end_date": DAY}, "1")]),
                         AIMessage("Done."))
    assert scenes == [] and out["reply"] == "Done."


def test_canvas_calculates_the_numbers(sched):
    s = Display(sched).canvas("Time", DAY, DAY, [
        {"type": "stat", "metric": "total_hours"}, {"type": "bars", "group_by": "person"},
        {"type": "bars", "group_by": "custom", "measure": "meetings", "groups": [{"label": "Investors", "title_contains": ["investor"]}]},
        {"type": "days"}])
    stat, person, custom, days = s["data"]["blocks"]
    assert stat["value"] == "1.5 hours"
    assert [(r["label"], r["text"]) for r in person["rows"]] == [("Sam Lee", "1 h"), ("Ava Chen", "0.5 h")]
    assert {r["label"]: r["value"] for r in custom["rows"]} == {"Investors": 1, "Other": 2}
    assert days["rows"][0]["gap"] == [f"{DAY}T09:30", f"{DAY}T13:00"]
    # It can be rebuilt from its saved params, which is how going back and reloading work.
    assert Display(sched).build("canvas", s["params"]) == s


def test_unknown_scene_is_refused(sched):
    with pytest.raises(GuardError):
        Display(sched).build("_card", {})


def test_old_database_gets_the_new_columns(tmp_path):
    path = str(tmp_path / "r.db")
    c = sqlite3.connect(path)
    c.executescript("""CREATE TABLE contacts (id INTEGER PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE,
        email TEXT NOT NULL, role TEXT, source TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        INSERT INTO contacts VALUES (1, 'Mia', 'mia', 'mia@acme.com', NULL, 'user', 'x', 'x'); PRAGMA user_version = 2;""")
    c.close()
    db = Database(path)
    assert db.get_contact("Mia").phone is None
    db.upsert_contact("Mia", "mia@acme.com", phone="555")
    db.upsert_contact("Mia", "mia@acme.com", role="Cofounder")
    assert db.get_contact("Mia").phone == "555"
    Database(path)  # opening again changes nothing


def test_meeting_and_person_scenes(marys, cal):
    d = Display(marys)
    uid = next(b.uid for b in cal.bookings.values() if b.title == "Design review")
    m = d.meeting(uid)["data"]
    assert m["event"]["title"] == "Design review" and m["people"][0]["name"] == "Ava Chen"
    p = d.build("person", {"name": "Mary Chen"})
    assert p["params"] == {"name": "Mary Chen"} and p["data"]["person"]["phone"] == "555-0132"


def test_moving_counts_the_current_time_as_free(marys, cal):
    from datetime import datetime

    from app.calcom import Attendee
    b = cal.seed("Roadmap", datetime(2030, 6, 17, 11, 0), 60, Attendee("Mary Chen", "mary.chen@example.com"))
    cal.people["marychen"] += [(11, 12)]  # their calendar is busy with this very meeting
    opens = lambda **k: [x[11:] for x in Display(marys).compare("Mary Chen", DAY, 60, **k)["data"]["open"]]
    assert "11:30" not in opens() and "11:30" in opens(move=b.uid)


def test_day_strips_are_in_date_order(sched):
    s = Display(sched).canvas("Focus", DAY, "2030-06-19", [{"type": "stat", "metric": "longest_open_stretch"}, {"type": "days"}])
    stat, days = s["data"]["blocks"]
    assert [r["date"] for r in days["rows"]] == [DAY, "2030-06-18", "2030-06-19"]
    assert stat["value"] == "Tuesday"  # the busy Monday is not the best day


def test_month_and_year_scenes(sched, cal):
    month = Display(sched).build("month", {"month": "2030-06"})["data"]
    assert (month["start"], month["end"]) == ("2030-05-26", "2030-07-06")  # whole weeks, Sunday to Saturday
    assert [e["start"][:10] for e in month["events"]].count(DAY) == 3
    assert Display(sched).build("year", {"year": 2030})["data"]["days"][DAY] == 3
    with pytest.raises(GuardError):
        Display(sched).build("month", {"month": "2030-13"})


def test_show_calendar_counts_only_the_asked_month(sched, cal):
    from datetime import datetime

    from app.calcom import Attendee
    cal.seed("July kickoff", datetime(2030, 7, 2, 10, 0), 30, Attendee("Sam Lee", "sam@example.com"))
    _, scenes, _ = run(sched, AIMessage("", tool_calls=[call("show_calendar", {"view": "month", "date": DAY}, "1")]), AIMessage("ok"))
    assert scenes[0]["name"] == "month" and any(e["title"] == "July kickoff" for e in scenes[0]["data"]["events"])
    tool = {t.name: t for t in build_tools(sched)}["show_calendar"]
    n = sum(e["start"].startswith("2030-06") for e in scenes[0]["data"]["events"])
    assert f"Meetings: {n}. " in tool.invoke({"view": "month", "date": DAY})
    assert "Meetings: 1" in tool.invoke({"view": "month", "date": "2030-07-01"})


def test_meeting_details_include_notes(sched, cal):
    b = next(b for b in cal.bookings.values() if b.title == "Design review")
    b.description = "Bring the mockups"
    assert Display(sched).meeting(b.uid)["data"]["event"]["description"] == "Bring the mockups"
    tool = {t.name: t for t in build_tools(sched)}["show_meeting"]
    assert "Bring the mockups" in tool.invoke({"booking_id": b.uid})  # the reply can use them too
