"""The owner's records: real tables, typed access, rules enforced in code."""

import sqlite3

import pytest
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from app.agent import build_agent
from app.db import Database
from app.scheduling import GuardError
from tests.conftest import DAY, ScriptedModel, call


def run(sched, script, text="hi", thread="t"):
    model = ScriptedModel(script=script)
    agent = build_agent(sched, model, checkpointer=InMemorySaver())
    out = agent.invoke({"messages": [{"role": "user", "content": text}]},
                       {"configurable": {"thread_id": thread}}, version="v2")
    return out.value["messages"], model


def tool_outputs(messages):
    return [m.content for m in messages if isinstance(m, ToolMessage)]


def system_text(model):
    return next(m for m in model.seen[0] if isinstance(m, SystemMessage)).content


def test_schema_constraints():
    db = Database()
    db.ensure_owner("America/New_York")
    with pytest.raises(sqlite3.IntegrityError):
        db.conn.execute("INSERT INTO contacts (name, name_key, email, source, created_at, updated_at) "
                        "VALUES ('x', 'x', 'not-an-email', 'user', '', '')")
    with pytest.raises(ValueError):
        db.set_working_hours(17, 9)
    with pytest.raises(sqlite3.IntegrityError):
        db.conn.execute("UPDATE owner SET day_start_hour = 30")


def test_file_database_survives_reopen(tmp_path):
    path = str(tmp_path / "records.db")
    db = Database(path)
    db.ensure_owner("America/New_York")
    db.upsert_contact("Mia Wong", "mia@acme.com", "cofounder")
    db.set_working_hours(10, None)
    db.conn.close()
    again = Database(path)
    assert again.get_contact("mia wong").email == "mia@acme.com"
    assert again.working_hours() == (10, None)


def test_email_change_is_recorded_and_booking_never_overwrites_user_contact():
    db = Database()
    db.upsert_contact("Jo Park", "jo@old.com")
    _, old = db.upsert_contact("jo  park", "jo@new.com")
    assert old == "jo@old.com"
    rows = db.conn.execute("SELECT old_email, new_email FROM contact_email_changes").fetchall()
    assert [tuple(r) for r in rows] == [("jo@old.com", "jo@new.com")]
    db.upsert_contact("Jo Park", "jo@typo.com", source="booking")
    assert db.get_contact("Jo Park").email == "jo@new.com"


def test_save_and_lookup_through_tools(sched):
    msgs, _ = run(sched, [
        AIMessage(content="", tool_calls=[call("save_contact", {"name": "Mia Wong", "email": "mia@acme.com",
                                                               "role": "cofounder"}, "a")]),
        AIMessage(content="", tool_calls=[call("lookup_contact", {"name": "cofounder"}, "b")]),
        AIMessage(content="", tool_calls=[call("save_contact", {"name": "Jo", "email": "nope"}, "c")]),
        AIMessage(content="ok"),
    ])
    out = tool_outputs(msgs)
    assert "mia@acme.com" in out[1]
    assert out[2].startswith("Not saved")


def test_working_hours_are_enforced_by_code(sched):
    sched.db.set_working_hours(10, 16)
    with pytest.raises(GuardError, match="outside the owner's meeting hours"):
        sched.check_book(f"{DAY}T09:30", 30, "Jo", "jo@example.com")
    with pytest.raises(GuardError, match="outside"):
        sched.check_book(f"{DAY}T15:45", 30, "Jo", "jo@example.com")  # ends 16:15
    slots = sched.free_slots(sched.parse_day(DAY), sched.parse_day(DAY), 30)
    assert slots and all(10 <= s.astimezone(sched.tz).hour < 16 for s in slots)


def test_notes_and_hours_reach_the_prompt_and_can_be_removed(sched):
    run(sched, [
        AIMessage(content="", tool_calls=[call("remember", {"note": "Call them syncs."}, "a"),
                                          call("set_working_hours", {"start_hour": 10, "end_hour": None}, "b")]),
        AIMessage(content="Noted."),
    ], thread="s1")
    _, model = run(sched, [AIMessage(content="hello")], thread="s2")
    assert "Call them syncs." in system_text(model) and "Meeting hours: from 10:00 AM" in system_text(model)

    note_id = sched.db.notes()[0][0]
    run(sched, [
        AIMessage(content="", tool_calls=[call("forget", {"note_id": note_id}, "f"),
                                          call("set_working_hours", {"start_hour": None, "end_hour": None}, "g")]),
        AIMessage(content="Done."),
    ], thread="s3")
    _, model = run(sched, [AIMessage(content="hello")], thread="s4")
    assert "Call them syncs." not in system_text(model) and "Meeting hours: no limit set" in system_text(model)


def test_record_writes_are_safe_to_repeat():
    # A voice turn can be cancelled and re-run, so memory tools may run twice.
    db = Database()
    db.ensure_owner("America/New_York")
    assert db.add_note("Call them syncs.") == db.add_note("call them syncs.")
    db.upsert_contact("Jo Park", "jo@acme.com")
    db.upsert_contact("Jo Park", "jo@acme.com")
    db.set_working_hours(10, None)
    db.set_working_hours(10, None)
    assert len(db.notes()) == 1 and len(db.list_contacts()) == 1 and db.working_hours() == (10, None)
    assert db.conn.execute("SELECT count(*) FROM contact_email_changes").fetchone()[0] == 0
