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


PIE = '''surface("page")
share = VegaChart({data: {name: "meetings"}, mark: "arc", encoding: {theta: {field: "hours", aggregate: "sum"}, color: {field: "person", type: "nominal"}}})
root = Column([Text(formatString("# ${/total_hours} hours")), share])'''


def test_canvas_gets_its_numbers_from_the_calendar(sched):
    s = Display(sched).canvas("Time", DAY, DAY, PIE + "\n$/total_hours = 99",
                              [{"label": "Investors", "title_contains": ["investor"]}])
    surface = s["data"]["messages"][0]["createSurface"]
    data, chart = surface["dataModel"], next(c for c in surface["components"] if c["component"] == "VegaChart")
    assert data["total_hours"] == 1.5 and data["meeting_count"] == 3  # not the 99 the model wrote
    assert chart["spec"]["datasets"] == {"meetings": data["meetings"]}
    assert [m["group"] for m in data["meetings"]].count("Investors") == 1
    assert data["meetings"][0]["start"].startswith(DAY) and data["longest_open"]["when"].endswith("9:30 AM – 1:00 PM")
    assert "Sam Lee 1, Ava Chen 0.5" in s["data"]["summary"]
    # It can be rebuilt from its saved params, which is how going back and reloading work.
    assert Display(sched).build("canvas", s["params"]) == s


@pytest.mark.parametrize("ui, says", [
    ('root = Text("a"', "not valid A2UI"),
    ('root = Image("http://x.com/a.png")', "Unknown component 'Image'"),
    ('root = Button(Text("Go"), _, openUrl("http://x.com"))', "openUrl"),
    ("just words", "not valid A2UI"),
    (PIE.replace('"arc"', '"pie"'), "Vega-Lite"),
    (PIE.replace('"person"', '"who"'), "No column who"),
    (PIE.replace('{name: "meetings"}', '{url: "http://x.com/a.json"}'), "Chart data must be"),
    (PIE.replace('{name: "meetings"}', '{values: [{person: "Sam", hours: 40}]}'), "Chart data must be"),
    (PIE.replace('mark: "arc"', 'mark: {type: "image", url: "http://x.com/a.png"}'), "can't link"),
    (PIE.replace('mark: "arc"', 'mark: {type: "arc", href: "http://x.com"}'), "can't link"),
])
def test_canvas_refuses_what_it_should_not_draw(sched, ui, says):
    with pytest.raises(GuardError, match=says):
        Display(sched).canvas("Time", DAY, DAY, ui)


CONTACTS_PIE = '''surface("page")
share = VegaChart({data: {name: "contacts"}, mark: "arc", encoding: {theta: {aggregate: "count"}, color: {field: "role", type: "nominal"}}})
root = Column([Text(formatString("# ${/contact_count} contacts")), share])'''


def test_canvas_charts_contacts_without_dates(sched):
    for name, role in [("Ann", "investor at Elm Capital"), ("Bo", "Investor, Pine"), ("Cy", "designer, contractor"), ("Di", None)]:
        sched.db.upsert_contact(name, f"{name}@x.com", role)
    s = Display(sched).canvas("Contacts", ui=CONTACTS_PIE)
    data = s["data"]["messages"][0]["createSurface"]["dataModel"]
    assert [(c["role"], c["company"]) for c in data["contacts"]] == [
        ("Investor", "Elm Capital"), ("Investor", "Pine"), ("Designer", "Unknown"), ("Unknown", "Unknown")]
    assert "4 saved contacts\ncontacts by role: Investor 2, Designer 1" in s["data"]["summary"]
    assert "start" not in s["params"] and Display(sched).build("canvas", s["params"]) == s
    with pytest.raises(GuardError, match="start_date"):  # meetings need a range
        Display(sched).canvas("Time", ui=PIE)
    with pytest.raises(GuardError, match="start_date"):
        Display(sched).canvas("Time", ui=PIE.replace("${/total_hours}", ""))


def test_page_code_in_a_reply_goes_back_to_the_model(sched):
    agent_out, scenes, out = run(sched, AIMessage("Here you go.\n<a2ui>\n" + CONTACTS_PIE + "\n</a2ui>"),
                                 AIMessage("", tool_calls=[call("show_canvas", {"title": "Contacts", "ui": CONTACTS_PIE}, "1")]),
                                 AIMessage("Here are your contacts."))
    assert out["reply"] == "Here are your contacts." and scenes[0]["name"] == "canvas"


def test_a_page_saved_by_an_older_version_is_refused_politely(sched):
    with pytest.raises(GuardError, match="can't be shown"):
        Display(sched).build("canvas", {"title": "Old", "start": DAY, "end": DAY, "blocks": []})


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


def test_open_time_is_in_date_order(sched):
    ui = 'surface("page")\nroot = List(_template($/open_time, r))\nr = Text($when)'
    data = Display(sched).canvas("Focus", DAY, "2030-06-19", ui)["data"]["messages"][0]["createSurface"]["dataModel"]
    assert list(dict.fromkeys(r["date"][:10] for r in data["open_time"])) == [DAY, "2030-06-18", "2030-06-19"]
    assert data["longest_open"]["day"] == "Tue Jun 18"  # the busy Monday is not the best day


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
