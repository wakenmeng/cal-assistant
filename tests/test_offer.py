"""Offered times: buttons come from checked data, not from the words of the reply."""

from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from app.agent import build_agent
from app.runtime import Assistant
from tests.conftest import DAY, ScriptedModel, call


def bot(sched, *script):
    model = ScriptedModel(script=list(script), seen=[])
    return Assistant(sched, build_agent(sched, model, checkpointer=InMemorySaver())), model


def offer(times, id="o1", reply="周一下午 2:00 还是 4:00？", **more):
    return AIMessage(content="", tool_calls=[call("offer_times", {"reply": reply, "times": times, **more}, id)])


def test_offer_is_the_reply_and_ends_the_turn(sched):
    b, model = bot(sched, offer([f"{DAY}T14:00", f"{DAY}T16:00"]), AIMessage(content="never used"))
    out = b.send("t", "周一下午有空吗？")
    assert out["reply"] == "周一下午 2:00 还是 4:00？"
    assert [t[:16] for t in out["times"]] == [f"{DAY}T14:00", f"{DAY}T16:00"]
    assert len(model.seen) == 1  # no extra model call
    last = b.history("t")["items"][-1]  # a reload shows the same buttons
    assert (last["role"], last["text"], last["times"]) == ("assistant", out["reply"], out["times"])


def test_the_next_message_goes_on_from_the_offer(sched):
    b, _ = bot(sched, offer([f"{DAY}T14:00"]), AIMessage(content="OK."))
    b.send("t", "free Monday?")
    out = b.send("t", "never mind")
    assert (out["reply"], out["times"]) == ("OK.", [])


def test_a_taken_time_never_becomes_a_button(sched):
    b, model = bot(sched, offer([f"{DAY}T13:00", f"{DAY}T14:00"]), offer([f"{DAY}T14:00"], "o2", "2:00 PM?"))
    out = b.send("t", "free Monday?")  # 1:00 PM is the investor call
    assert out["reply"] == "2:00 PM?" and [t[:16] for t in out["times"]] == [f"{DAY}T14:00"]
    assert "Not open" in model.seen[1][-1].text
    assert [i["role"] for i in b.history("t")["items"]] == ["user", "assistant"]


def test_moving_a_meeting_may_offer_times_it_covers_now(sched, cal):
    uid = next(b.uid for b in cal.bookings.values() if b.title == "Investor call")
    b, _ = bot(sched, offer([f"{DAY}T13:00"], reschedule_booking_id=uid))
    assert len(b.send("t", "move it")["times"]) == 1


def test_offer_must_be_called_alone(sched):
    both = AIMessage(content="", tool_calls=[call("find_free_slots", {"start_date": DAY, "end_date": DAY}, "a"),
                                             call("offer_times", {"reply": "2?", "times": [f"{DAY}T14:00"]}, "b")])
    b, model = bot(sched, both, offer([f"{DAY}T14:00"], "c", "2:00 PM?"))
    assert b.send("t", "free Monday?")["reply"] == "2:00 PM?"
    assert "alone" in model.seen[1][-1].text
