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


def test_chat_books_at_once_and_a_cancel_waits_for_the_user_over_http(tmp_path, monkeypatch):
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
    assert r["reply"] == "Intro with Jo booked." and r["pending"] is None and r["done"][0]["ok"]
    events = http.get("/api/day", params={"date": start[:10]}).json()
    assert any(e["start"] == start for e in events)
    assert http.post("/api/feedback", json={"run_id": r["run_id"], "score": 1}).json() == {"ok": True}

    model.script.extend([_cancel(r["done"][0]["uid"], "c2"), AIMessage(content="Cancelled.")])
    r = http.post("/api/chat", json={"thread_id": "x", "message": "cancel it"}).json()
    assert r["pending"]["actions"][0]["preview"]["kind"] == "cancel" and r["done"] == []
    r = http.post("/api/decision", json={"thread_id": "x", "approve": True}).json()
    assert r["reply"] == "Cancelled." and r["pending"] is None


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


def _cancel(uid, call_id):
    return AIMessage(content="", tool_calls=[call("cancel_meeting", {"booking_id": uid}, call_id)])


def _upcoming(bot, n=2):
    now = bot.sched.now()
    return [b.uid for b in sorted(bot.sched.client.bookings.values(), key=lambda b: b.start)
            if b.start > now and b.status == "accepted"][:n]


def test_message_replaces_open_card_and_old_confirm_is_ignored(tmp_path, monkeypatch):
    bot, model, _ = _bot(tmp_path, monkeypatch)
    u1, u2 = _upcoming(bot)
    model.script.extend([_cancel(u1, "c1"), _cancel(u2, "c2"), AIMessage(content="Cancelled.")])
    bookings = bot.sched.client.bookings

    old = bot.send("x", "cancel my next meeting")["pending"]
    new = bot.send("x", "no, the one after")["pending"]
    assert new["actions"][0]["preview"]["uid"] == u2 and new["id"] != old["id"]

    out = bot.decide("x", True, pending_id=old["id"])
    assert out["stale"] and bookings[u1].status == bookings[u2].status == "accepted"
    out = bot.decide("x", True, pending_id=new["id"])
    assert [d["ok"] for d in out["done"]] == [True] and bookings[u2].status == "cancelled"
    assert bookings[u1].status == "accepted"

    roles = [(i["role"], i["text"]) for i in bot.history("x")["items"] if i["role"] != "asked"]
    assert roles[:2] == [("user", "cancel my next meeting"), ("user", "no, the one after")]
    assert [r for r, _ in roles[2:]] == ["done", "assistant"]


def test_a_yes_in_words_runs_the_card_without_a_second_one(tmp_path, monkeypatch):
    bot, model, _ = _bot(tmp_path, monkeypatch)
    u1, u2 = _upcoming(bot)
    bookings = bot.sched.client.bookings
    model.script.extend([_cancel(u1, "c1"), _cancel(u1, "c2"), AIMessage(content="Cancelled.")])
    assert bot.send("x", "cancel my next meeting")["pending"]
    out = bot.send("x", "Yes, please notify him.")
    assert out["pending"] is None and [d["tool"] for d in out["done"]] == ["cancel_meeting"]
    assert bookings[u1].status == "cancelled" and bookings[u2].status == "accepted"
    assert [i["approved"] for i in bot.history("x")["items"] if i["role"] == "asked"] == [True]  # not struck out

    # The yes was for that card only: it covers no other meeting, and no later request.
    model.script.extend([_cancel(u2, "c3"), AIMessage(content="It's a sync."), _cancel(u2, "c4")])
    assert bot.send("x", "cancel the one after too")["pending"]
    assert bot.send("x", "what is it about?")["pending"] is None
    assert bot.send("x", "ok, cancel it")["pending"] and bookings[u2].status == "accepted"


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
    steps = [x["step"] for x in lines if "step" in x]
    assert steps == ["find_free_slots", "book_meeting"]
    assert lines[-1]["result"]["done"][0]["ok"] and lines[-1]["result"]["pending"] is None
    monkeypatch.setattr(bot, "send", lambda *a: 1 / 0)
    assert post(message="boom") == [{"error": "The assistant hit an error."}]  # no internals leak to the page


def _texts(bot, thread="x"):
    return [(i["role"], i["text"]) for i in bot.history(thread)["items"] if i["role"] != "asked"]


def test_amend_replaces_the_finished_turn(tmp_path, monkeypatch):
    bot, model, _ = _bot(tmp_path, monkeypatch)
    u1, u2 = _upcoming(bot)
    model.script.extend([AIMessage(content="Hi."), AIMessage(content="Which one?"), _cancel(u1, "c1"), _cancel(u2, "c2"),
                         AIMessage(content="Cancelled.")])
    bot.send("x", "hello")
    bot.send("x", "cancel my meeting")
    old = bot.send("x", "cancel my meeting with jo", amend=True)["pending"]
    assert _texts(bot) == [("user", "hello"), ("assistant", "Hi."), ("user", "cancel my meeting with jo")]
    # The fuller message can also replace a card that is already open.
    new = bot.send("x", "cancel my meeting with jo, the later one", amend=True)["pending"]
    assert _texts(bot)[2:] == [("user", "cancel my meeting with jo, the later one")]
    assert bot.decide("x", True, pending_id=old["id"])["stale"]
    assert bot.decide("x", True, pending_id=new["id"])["done"][0]["ok"]
    assert bot.sched.client.bookings[u2].status == "cancelled" and bot.sched.client.bookings[u1].status == "accepted"


def test_amend_never_undoes_a_write(tmp_path, monkeypatch):
    """A booking runs at once, so a turn that booked is kept and the added words become a new message."""
    bot, model, (a, _) = _bot(tmp_path, monkeypatch)
    model.script.extend([_book(a, "c1"), AIMessage(content="Booked."), AIMessage(content="Sure.")])
    before = len(bot.sched.client.bookings)
    assert bot.send("x", "book jo")["done"][0]["ok"]
    bot.send("x", "book jo and thanks", amend=True)
    assert _texts(bot)[:2] == [("user", "book jo"), ("done", _texts(bot)[1][1])]
    assert [r for r, _ in _texts(bot)] == ["user", "done", "assistant", "user", "assistant"]
    assert _texts(bot)[3] == ("user", "and thanks") and len(bot.sched.client.bookings) == before + 1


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
    """The browser gets a short-lived client key and the session config, never the API key."""
    _bot(tmp_path, monkeypatch)
    sent = {}

    def post(url, **kw):
        sent.update(kw, url=url)
        return httpx.Response(200, json={"value": "ek_test", "expires_at": 0, "session": kw["json"]["session"]})

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(voice.httpx, "post", post)
    r = TestClient(server.app).post("/api/voice")
    body = r.json()
    assert r.status_code == 200 and body["key"] == "ek_test" and "sk-test" not in r.text
    assert sent["url"] == voice.CLIENT_SECRETS_URL and sent["headers"]["Authorization"] == "Bearer sk-test"
    session = sent["json"]["session"]
    turns = session["audio"]["input"]["turn_detection"]
    assert turns["type"] == "semantic_vad" and turns["create_response"] is False
    heard = session["audio"]["input"]["transcription"]
    assert "Ava Chen" in heard["keywords"] and "calendar assistant" in heard["prompt"]
    # The SDK sends its config again once connected, so it must match what the key was made for.
    sdk = body["config"]["audio"]["input"]
    assert sdk["turnDetection"] == {"type": "semantic_vad", "eagerness": turns["eagerness"],
                                    "createResponse": False, "interruptResponse": False}
    assert sdk["transcription"] == session["audio"]["input"]["transcription"]
    monkeypatch.delenv("OPENAI_API_KEY")
    assert TestClient(server.app).post("/api/voice").status_code == 503


def test_history_keeps_what_answered_cards_asked(sched):
    import uuid

    from langchain_core.messages import AIMessage
    from langgraph.checkpoint.memory import InMemorySaver

    from app.agent import build_agent
    from app.runtime import Assistant
    from tests.conftest import ScriptedModel, call

    now = sched.now()
    uids = [b.uid for b in sorted(sched.client.bookings.values(), key=lambda b: b.start)
            if b.start > now and b.status == "accepted"][:3]

    def cancel(uid):
        return AIMessage("", tool_calls=[call("cancel_meeting", {"booking_id": uid}, uuid.uuid4().hex)])

    model = ScriptedModel(script=[cancel(uids[0]), cancel(uids[1]), AIMessage("OK."), cancel(uids[2]), AIMessage("Cancelled.")])
    bot = Assistant(sched, build_agent(sched, model, checkpointer=InMemorySaver()))
    asked = lambda: [(uids.index(i["actions"][0]["preview"]["uid"]), i["approved"])  # noqa: E731
                     for i in bot.history("t")["items"] if i["role"] == "asked"]
    bot.send("t", "cancel the first")
    assert asked() == []  # still open: the card itself shows it
    bot.send("t", "the second, I mean")  # replaced
    assert asked() == [(0, False)]
    bot.decide("t", False)
    bot.send("t", "the third then")
    bot.decide("t", True)
    assert asked() == [(0, False), (1, False), (2, True)]
    assert [i["role"] for i in bot.history("t")["items"]][-3:] == ["asked", "done", "assistant"]

def test_the_transcriber_knows_the_contacts(sched):
    """Saved contacts are hints too, and a name the API would refuse is left out."""
    sched.db.upsert_contact("Zed Quill", "zed@acme.com")
    sched.db.upsert_contact("Bad <Name>", "bad@acme.com")
    hints = voice.names(sched)
    assert "Zed Quill" in hints and "Bad <Name>" not in hints and len(hints) == len(set(hints))
