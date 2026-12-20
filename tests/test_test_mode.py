"""The page's test-mode switch: the same app against the mock cal.com, in its own databases."""

from datetime import timedelta

from langchain_core.messages import AIMessage
from starlette.testclient import TestClient

from app import server
from app.config import Settings
from app.runtime import Assistant
from tests.conftest import ScriptedModel


def settings(tmp_path) -> Settings:
    return Settings(cal_api_key="cal_live_should_not_be_used", db_path=str(tmp_path / "a.db"),
                    user_timezone="America/New_York", calendar_sync_seconds=0)


def test_test_mode_uses_the_mock_and_its_own_databases(tmp_path):
    bot = Assistant.from_settings(settings(tmp_path), model=ScriptedModel(script=[AIMessage(content="ok")]),
                                  test_mode=True)
    assert bot.mode == "test"
    # Demo meetings come over HTTP from the in-process mock, through the cache.
    now = bot.sched.now()
    events = bot.sched.client.list_bookings(now - timedelta(days=1), now + timedelta(days=10))
    assert {"Design review", "Investor update"} <= {e.title for e in events}
    # Test contacts are there, and nothing was written next to the live databases.
    assert bot.sched.db.get_contact("Ava Chen").email == "ava@acme.com"
    assert (tmp_path / "test" / "a.db").exists() and not (tmp_path / "records.db").exists()


def test_header_picks_the_mode(monkeypatch):
    seen = []
    class Bot:
        def __init__(self, mode):
            seen.append(mode)

        def history(self, thread_id):
            return {"items": []}

    monkeypatch.setattr(server, "_build", Bot)
    c = TestClient(server.app)
    assert c.get("/api/info", headers={"X-Cal-Mode": "test"}).json()["mode"] == "test"
    assert c.get("/api/info").json()["calendar"] in ("cal.com", "demo")
    c.get("/api/thread", params={"thread_id": "x"}, headers={"X-Cal-Mode": "test"})
    c.get("/api/thread", params={"thread_id": "x"})
    assert seen == ["test", "live"]


def test_unknown_mode_is_refused_not_sent_to_live(monkeypatch):
    monkeypatch.setattr(server, "_build", lambda mode: (_ for _ in ()).throw(AssertionError("built " + mode)))
    c = TestClient(server.app)
    r = c.get("/api/thread", params={"thread_id": "x"}, headers={"X-Cal-Mode": "staging"})
    assert r.status_code == 400 and "staging" in r.json()["detail"]


def test_test_mode_that_cannot_start_is_an_error_not_live(monkeypatch):
    built = []

    def build(mode):
        built.append(mode)
        raise RuntimeError("mock broke")

    monkeypatch.setattr(server, "_build", build)
    c = TestClient(server.app, raise_server_exceptions=False)
    r = c.get("/api/thread", params={"thread_id": "x"}, headers={"X-Cal-Mode": "test"})
    assert r.status_code == 503 and built == ["test"]


def test_a_thread_does_not_cross_modes(tmp_path):
    from langchain_core.messages import AIMessage as AI
    from tests.conftest import call
    s = settings(tmp_path)
    s.cal_api_key = ""  # live side on the demo calendar for this test
    book = [AI(content="", tool_calls=[call("lookup_contact", {"name": "Ava"}, "a")]), AI(content="Ava is ava@acme.com.")]
    test_bot = Assistant.from_settings(s, model=ScriptedModel(script=book), test_mode=True)
    live_bot = Assistant.from_settings(s, model=ScriptedModel(script=[AI(content="hi")]))
    test_bot.send("t1", "who is Ava?")
    assert live_bot.history("t1")["items"] == []  # the live side has never seen this thread
    assert live_bot.decide("t1", True)["stale"]  # and can't answer its cards
    assert live_bot.sched.db.get_contact("Alex Wong") is None  # test contacts stay in test
