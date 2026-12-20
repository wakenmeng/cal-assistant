"""The API layer end to end with a scripted model and the demo calendar."""

import json
import threading
import time
from datetime import timedelta

import httpx
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

import app.server as server
from app import voice
from app.config import Settings
from app.runtime import Assistant, TurnCancelled
from tests.conftest import ScriptedModel, call


def test_chat_confirm_flow_over_http(tmp_path, monkeypatch):
    settings = Settings(cal_api_key="", db_path=str(tmp_path / "a.db"), user_timezone="America/New_York")
    model = ScriptedModel(script=[])
    bot = Assistant.from_settings(settings, model=model)
    # Pick a free slot on the seeded demo calendar.
    day = next(b.start for b in bot.sched.client.bookings.values())
    slots = bot.sched.client.free_slots(1, day - timedelta(hours=12), day + timedelta(hours=12))
    start = bot.sched.local_iso(slots[-1])
    model.script.extend([
        AIMessage(content="", tool_calls=[call("book_meeting", {
            "start": start, "attendee_name": "Jo", "attendee_email": "jo@example.com"}, "c1")]),
        AIMessage(content="Intro with Jo booked."),
    ])
    monkeypatch.setattr(server, "assistant", lambda: bot)

    http = TestClient(server.app)
    r = http.post("/api/chat", json={"thread_id": "x", "message": "book jo"}).json()
    assert r["pending"]["actions"][0]["preview"]["kind"] == "book"
    r = http.post("/api/decision", json={"thread_id": "x", "approve": True}).json()
    assert r["reply"] == "Intro with Jo booked." and r["pending"] is None
    events = http.get("/api/day", params={"date": start[:10]}).json()
    assert any(e["start"] == start for e in events)
    assert http.post("/api/feedback", json={"run_id": r["run_id"], "score": 1}).json() == {"ok": True}


def _bot(tmp_path, monkeypatch):
    settings = Settings(cal_api_key="", db_path=str(tmp_path / "a.db"), user_timezone="America/New_York")
    model = ScriptedModel(script=[])
    bot = Assistant.from_settings(settings, model=model)
    monkeypatch.setattr(server, "assistant", lambda: bot)
    day = next(b.start for b in bot.sched.client.bookings.values())
    slots = bot.sched.client.free_slots(1, day - timedelta(hours=12), day + timedelta(hours=12))
    return bot, model, [bot.sched.local_iso(s) for s in slots[-2:]]


def _book(start, call_id):
    return AIMessage(content="", tool_calls=[call("book_meeting", {
        "start": start, "attendee_name": "Jo", "attendee_email": "jo@example.com"}, call_id)])


def test_message_replaces_open_card_and_old_confirm_is_ignored(tmp_path, monkeypatch):
    bot, model, (a, b) = _bot(tmp_path, monkeypatch)
    before = len(bot.sched.client.bookings)
    model.script.extend([_book(a, "c1"), _book(b, "c2"), AIMessage(content="Booked.")])

    old = bot.send("x", "book jo")["pending"]
    new = bot.send("x", "make it later")["pending"]
    assert new["actions"][0]["preview"]["start"] == b and new["id"] != old["id"]

    out = bot.decide("x", True, pending_id=old["id"])
    assert out["stale"] and len(bot.sched.client.bookings) == before
    out = bot.decide("x", True, pending_id=new["id"])
    assert [d["ok"] for d in out["done"]] == [True] and len(bot.sched.client.bookings) == before + 1
    assert out["done"][0]["uid"] in bot.sched.client.bookings

    roles = [(i["role"], i["text"]) for i in bot.history("x")["items"] if i["role"] != "asked"]
    assert roles[:2] == [("user", "book jo"), ("user", "make it later")]
    assert [r for r, _ in roles[2:]] == ["done", "assistant"]


def test_stream_reports_steps_then_result(tmp_path, monkeypatch):
    bot, model, (a, _) = _bot(tmp_path, monkeypatch)
    model.script.extend([
        AIMessage(content="", tool_calls=[call("find_free_slots", {"start_date": a[:10], "end_date": a[:10]}, "c1")]),
        _book(a, "c2"), AIMessage(content="Booked."),
    ])
    http = TestClient(server.app)

    def post(**body):
        return [json.loads(x) for x in http.post("/api/stream", json={"thread_id": "x", **body}).text.splitlines()]

    lines = post(message="book jo")
    assert lines[0] == {"step": "find_free_slots"}
    card = lines[-1]["result"]["pending"]
    assert http.get("/api/thread", params={"thread_id": "x"}).json()["pending"]["id"] == card["id"]
    lines = post(approve=True, pending_id=card["id"])
    assert lines[0] == {"step": "book_meeting"} and lines[-1]["result"]["done"][0]["ok"]
    monkeypatch.setattr(bot, "send", lambda *a: 1 / 0)
    assert post(message="boom") == [{"error": "The assistant hit an error."}]  # no internals leak to the page


def _texts(bot, thread="x"):
    return [(i["role"], i["text"]) for i in bot.history(thread)["items"] if i["role"] != "asked"]


def test_amend_replaces_the_finished_turn(tmp_path, monkeypatch):
    bot, model, (a, b) = _bot(tmp_path, monkeypatch)
    model.script.extend([AIMessage(content="Hi."), AIMessage(content="Which day?"), _book(a, "c1"), _book(b, "c2"),
                         AIMessage(content="Booked.")])
    bot.send("x", "hello")
    bot.send("x", "book jo")
    old = bot.send("x", "book jo on thursday", amend=True)["pending"]
    assert _texts(bot) == [("user", "hello"), ("assistant", "Hi."), ("user", "book jo on thursday")]
    # The fuller message can also replace a card that is already open.
    new = bot.send("x", "book jo on thursday, late", amend=True)["pending"]
    assert _texts(bot)[2:] == [("user", "book jo on thursday, late")]
    before = len(bot.sched.client.bookings)
    assert bot.decide("x", True, pending_id=old["id"])["stale"]
    assert bot.decide("x", True, pending_id=new["id"])["done"][0]["ok"]
    assert len(bot.sched.client.bookings) == before + 1


def test_amend_never_undoes_a_confirmed_action(tmp_path, monkeypatch):
    bot, model, (a, _) = _bot(tmp_path, monkeypatch)
    model.script.extend([_book(a, "c1"), AIMessage(content="Booked."), AIMessage(content="Sure.")])
    card = bot.send("x", "book jo")["pending"]
    bot.decide("x", True, pending_id=card["id"])
    bot.send("x", "and thanks", amend=True)
    assert [r for r, _ in _texts(bot)] == ["user", "done", "assistant", "user", "assistant"]


def test_amend_cancels_a_running_turn(tmp_path, monkeypatch):
    bot, model, (a, _) = _bot(tmp_path, monkeypatch)
    model.script.extend([
        AIMessage(content="", tool_calls=[call("find_free_slots", {"start_date": a[:10], "end_date": a[:10]}, "c1")]),
        AIMessage(content="Thursday it is."),
    ])
    started, release, result = threading.Event(), threading.Event(), {}

    def on_step(_):
        started.set()
        release.wait(5)

    def first():
        try:
            result["out"] = bot.send("x", "book jo", on_step)
        except TurnCancelled:
            result["cancelled"] = True

    t = threading.Thread(target=first)
    t.start()
    assert started.wait(5)
    second = threading.Thread(target=lambda: result.update(second=bot.send("x", "book jo thursday", amend=True)))
    second.start()
    while not bot._turns["x"].cancel.is_set():
        time.sleep(0.01)
    release.set()
    t.join(5), second.join(5)
    assert result.get("cancelled") and result["second"]["reply"] == "Thursday it is."
    assert _texts(bot) == [("user", "book jo thursday"), ("assistant", "Thursday it is.")]


def test_voice_session_keeps_the_key_on_the_server(tmp_path, monkeypatch):
    _bot(tmp_path, monkeypatch)
    sent = {}

    def post(url, **kw):
        sent.update(kw, url=url)
        return httpx.Response(201, text="v=0 answer")

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(voice.httpx, "post", post)
    r = TestClient(server.app).post("/api/voice", content="v=0 offer")
    assert r.text == "v=0 answer" and "sk-test" not in r.text
    session = json.loads(sent["files"]["session"][1])
    turns = session["audio"]["input"]["turn_detection"]
    assert turns["type"] == "semantic_vad" and turns["create_response"] is False
    assert "Ava Chen" in session["audio"]["input"]["transcription"]["keywords"]
    monkeypatch.delenv("OPENAI_API_KEY")
    assert TestClient(server.app).post("/api/voice", content="x").status_code == 503


def test_history_keeps_what_answered_cards_asked(sched):
    import uuid

    from langchain_core.messages import AIMessage
    from langgraph.checkpoint.memory import InMemorySaver

    from app.agent import build_agent
    from app.runtime import Assistant
    from tests.conftest import DAY, ScriptedModel, call

    def book(hour):
        args = {"start": f"{DAY}T{hour}:00", "attendee_name": "Jo", "attendee_email": "jo@example.com"}
        return AIMessage("", tool_calls=[call("book_meeting", args, uuid.uuid4().hex)])

    model = ScriptedModel(script=[book(10), book(11), AIMessage("OK."), book(12), AIMessage("Booked.")])
    bot = Assistant(sched, build_agent(sched, model, checkpointer=InMemorySaver()))
    asked = lambda: [(i["actions"][0]["preview"]["start"][11:13], i["approved"])
                     for i in bot.history("t")["items"] if i["role"] == "asked"]
    bot.send("t", "book Jo at 10")
    assert asked() == []  # still open: the card itself shows it
    bot.send("t", "make it 11")  # replaced
    assert asked() == [("10", False)]
    bot.decide("t", False)
    bot.send("t", "noon then")
    bot.decide("t", True)
    assert asked() == [("10", False), ("11", False), ("12", True)]
    assert [i["role"] for i in bot.history("t")["items"]][-3:] == ["asked", "done", "assistant"]
