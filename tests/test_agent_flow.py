"""End-to-end agent flows with a scripted model: guard -> confirm -> execute."""

import json

from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.agent import build_agent
from tests.conftest import DAY, ScriptedModel, call

CFG = {"configurable": {"thread_id": "t1"}}


def make(sched, script):
    model = ScriptedModel(script=script)
    agent = build_agent(sched, model, checkpointer=InMemorySaver())
    return agent, model


def interrupts(result):
    return result.interrupts if hasattr(result, "interrupts") else result.get("__interrupt__", [])


def test_book_pauses_for_confirmation_then_books(sched, cal):
    args = {"start": f"{DAY}T14:00", "attendee_name": "Jo", "attendee_email": "jo@example.com"}
    agent, _ = make(sched, [
        AIMessage(content="", tool_calls=[call("book_meeting", args, "c1")]),
        AIMessage(content="Booked."),
    ])
    r = agent.invoke({"messages": [{"role": "user", "content": "book Jo at 2"}]}, CFG, version="v2")
    pending = interrupts(r)
    assert len(pending) == 1
    req = pending[0].value["action_requests"][0]
    assert req["name"] == "book_meeting"
    assert json.loads(req["description"])["start"] == f"{DAY}T14:00"
    assert cal.calls == []  # nothing written before the user confirms

    r = agent.invoke(Command(resume={"decisions": [{"type": "approve"}]}), CFG, version="v2")
    assert cal.calls and cal.calls[0][0] == "create"
    tool_msgs = [m for m in r.value["messages"] if isinstance(m, ToolMessage)]
    assert "Booked" in tool_msgs[-1].content


def test_reject_does_not_write(sched, cal):
    uid = next(b.uid for b in cal.bookings.values() if b.title == "Investor call")
    agent, _ = make(sched, [
        AIMessage(content="", tool_calls=[call("cancel_meeting", {"booking_id": uid}, "c1")]),
        AIMessage(content="Kept it."),
    ])
    agent.invoke({"messages": [{"role": "user", "content": "cancel investor call"}]}, CFG, version="v2")
    agent.invoke(Command(resume={"decisions": [{"type": "reject"}]}), CFG, version="v2")
    assert cal.calls == []
    assert cal.bookings[uid].status == "accepted"


def test_guard_blocks_bad_slot_before_asking_user(sched, cal):
    bad = {"start": f"{DAY}T13:00", "attendee_name": "Jo", "attendee_email": "jo@example.com"}
    good = {"start": f"{DAY}T14:00", "attendee_name": "Jo", "attendee_email": "jo@example.com"}
    agent, model = make(sched, [
        AIMessage(content="", tool_calls=[call("book_meeting", bad, "c1")]),
        AIMessage(content="", tool_calls=[call("book_meeting", good, "c2")]),
    ])
    r = agent.invoke({"messages": [{"role": "user", "content": "book Jo at 1"}]}, CFG, version="v2")
    # The model saw the guard's error and tried again; only the valid call reached the user.
    second_call_input = model.seen[1]
    errs = [m for m in second_call_input if isinstance(m, ToolMessage)]
    assert "not an open slot" in errs[-1].content
    req = interrupts(r)[0].value["action_requests"][0]
    assert req["args"]["start"] == f"{DAY}T14:00"
    assert cal.calls == []


def test_slot_taken_while_user_decides(sched, cal):
    args = {"start": f"{DAY}T14:00", "attendee_name": "Jo", "attendee_email": "jo@example.com"}
    agent, _ = make(sched, [
        AIMessage(content="", tool_calls=[call("book_meeting", args, "c1")]),
        AIMessage(content="That time was just taken."),
    ])
    agent.invoke({"messages": [{"role": "user", "content": "book Jo at 2"}]}, CFG, version="v2")
    # Someone else grabs 14:00 before the user clicks confirm.
    cal.create_booking(1, sched.parse_local(f"{DAY}T14:00"), "Other", "o@example.com", "UTC", None)
    r = agent.invoke(Command(resume={"decisions": [{"type": "approve"}]}), CFG, version="v2")
    last_tool = [m for m in r.value["messages"] if isinstance(m, ToolMessage)][-1]
    assert last_tool.content.startswith("Not booked")
    assert [c for c in cal.calls if c[2] == "jo@example.com"] == []


def test_booking_saves_contact_for_next_time(sched, cal):
    args = {"start": f"{DAY}T14:00", "attendee_name": "Jo Park", "attendee_email": "jo@example.com"}
    agent, _ = make(sched, [
        AIMessage(content="", tool_calls=[call("book_meeting", args, "c1")]),
        AIMessage(content="Booked."),
        AIMessage(content="", tool_calls=[call("lookup_contact", {"name": "jo"}, "c2")]),
        AIMessage(content="Found Jo."),
    ])
    agent.invoke({"messages": [{"role": "user", "content": "book"}]}, CFG, version="v2")
    agent.invoke(Command(resume={"decisions": [{"type": "approve"}]}), CFG, version="v2")
    r = agent.invoke({"messages": [{"role": "user", "content": "jo's email?"}]},
                     {"configurable": {"thread_id": "t2"}}, version="v2")
    last_tool = [m for m in r.value["messages"] if isinstance(m, ToolMessage)][-1]
    assert "jo@example.com" in last_tool.content
