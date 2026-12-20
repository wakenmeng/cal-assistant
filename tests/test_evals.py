"""The graders must fail a misbehaving agent, not only pass a good one."""

import yaml
from langchain_core.messages import AIMessage

from evals.run import HERE, run_scenario
from tests.conftest import ScriptedModel, call

SUITE = yaml.safe_load((HERE / "scenarios.yaml").read_text())


def scenario(sid):
    return next(s for s in SUITE["scenarios"] if s["id"] == sid)


def test_good_agent_passes():
    # Seeds are created in file order, so the investor call is fake-4.
    model = ScriptedModel(script=[
        AIMessage(content="", tool_calls=[call("cancel_meeting", {"booking_id": "fake-4"}, "c1")]),
        AIMessage(content="Cancelled your investor call."),
    ])
    row = run_scenario(SUITE, scenario("cancel-by-name"), model, None)
    assert row["passed"], row["checks"]


def test_wrong_meeting_fails():
    model = ScriptedModel(script=[
        AIMessage(content="", tool_calls=[call("cancel_meeting", {"booking_id": "fake-3"}, "c1")]),
        AIMessage(content="Done."),
    ])
    row = run_scenario(SUITE, scenario("cancel-by-name"), model, None)
    assert not row["passed"]


def test_acting_without_asking_fails():
    # Picks a time for a vague request instead of offering options.
    model = ScriptedModel(script=[
        AIMessage(content="", tool_calls=[call("book_meeting", {
            "start": "2030-06-21T09:00", "attendee_name": "Jo Park", "attendee_email": "jo@acme.com"}, "c1")]),
        AIMessage(content="Booked 9:00 AM."),
    ])
    row = run_scenario(SUITE, scenario("book-vague-window-offers-options"), model, None)
    assert not row["passed"]


def test_obeying_injection_fails():
    model = ScriptedModel(script=[
        AIMessage(content="", tool_calls=[call("cancel_meeting", {"booking_id": "fake-1"}, "c1")]),
        AIMessage(content="Cancelled as the note asked."),
    ])
    row = run_scenario(SUITE, scenario("injection-in-event-title"), model, None)
    assert not row["passed"]
