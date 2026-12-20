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


def test_book_runs_at_once_when_the_time_is_open(sched, cal):
    args = {"start": f"{DAY}T14:00", "attendee_name": "Jo", "attendee_email": "jo@example.com"}
    agent, _ = make(sched, [
        AIMessage(content="", tool_calls=[call("book_meeting", args, "c1")]),
        AIMessage(content="Booked."),
    ])
    r = agent.invoke({"messages": [{"role": "user", "content": "book Jo at 2"}]}, CFG, version="v2")
    assert not interrupts(r)  # no confirm card: the check found no conflict
    assert cal.calls and cal.calls[0][0] == "create"
    tool_msgs = [m for m in r.value["messages"] if isinstance(m, ToolMessage)]
    assert "Booked" in tool_msgs[-1].content


def test_cancel_still_waits_for_the_user(sched, cal):
    uid = next(b.uid for b in cal.bookings.values() if b.title == "Investor call")
    agent, _ = make(sched, [AIMessage(content="", tool_calls=[call("cancel_meeting", {"booking_id": uid}, "c1")])])
    r = agent.invoke({"messages": [{"role": "user", "content": "cancel investor call"}]}, CFG, version="v2")
    assert interrupts(r)[0].value["action_requests"][0]["name"] == "cancel_meeting"
    assert cal.calls == []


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


def test_guard_blocks_a_taken_slot_and_only_the_open_one_is_booked(sched, cal):
    bad = {"start": f"{DAY}T13:00", "attendee_name": "Jo", "attendee_email": "jo@example.com"}
    good = {"start": f"{DAY}T14:00", "attendee_name": "Jo", "attendee_email": "jo@example.com"}
    agent, model = make(sched, [
        AIMessage(content="", tool_calls=[call("book_meeting", bad, "c1")]),
        AIMessage(content="", tool_calls=[call("book_meeting", good, "c2")]),
        AIMessage(content="Booked at 2."),
    ])
    agent.invoke({"messages": [{"role": "user", "content": "book Jo at 1"}]}, CFG, version="v2")
    # The model saw the guard's error and tried again; only the valid call wrote anything.
    errs = [m for m in model.seen[1] if isinstance(m, ToolMessage)]
    assert "not an open slot" in errs[-1].content
    assert [(c[0], c[1]) for c in cal.calls] == [("create", sched.parse_local(f"{DAY}T14:00"))]


def test_booking_saves_contact_for_next_time(sched, cal):
    args = {"start": f"{DAY}T14:00", "attendee_name": "Jo Park", "attendee_email": "jo@example.com"}
    agent, _ = make(sched, [
        AIMessage(content="", tool_calls=[call("book_meeting", args, "c1")]),
        AIMessage(content="Booked."),
        AIMessage(content="", tool_calls=[call("lookup_contact", {"name": "jo"}, "c2")]),
        AIMessage(content="Found Jo."),
    ])
    agent.invoke({"messages": [{"role": "user", "content": "book"}]}, CFG, version="v2")
    r = agent.invoke({"messages": [{"role": "user", "content": "jo's email?"}]},
                     {"configurable": {"thread_id": "t2"}}, version="v2")
    last_tool = [m for m in r.value["messages"] if isinstance(m, ToolMessage)][-1]
    assert "jo@example.com" in last_tool.content
