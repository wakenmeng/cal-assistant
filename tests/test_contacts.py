"""Contact search: every word, any field, typos, counts and pages. The data is mockcal/demo.json."""

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, ToolMessage

from app import server
from app.config import Settings
from app.db import Database
from app.runtime import Assistant
from mockcal.contacts import seed_contacts
from tests.conftest import ScriptedModel, call


@pytest.fixture
def db():
    d = Database()
    seed_contacts(d)
    return d


@pytest.mark.parametrize("query, names", [
    ("Alex", ["Alex Rivera", "Alex Wong"]),                       # same first name: the agent has to ask
    ("investor brightline", ["Esther Shah", "Mia Torres", "Priscilla Oliveira"]),  # every word, any field
    ("@northwind.io", ["Chloe Martin", "Oscar Sokolov", "Owen Price", "Sam Lee", "Yara Ortiz"]),  # email domain
    ("Kim", ["Jordan Kim", "Nora Kim"]),
    ("wu", ["Henry Wu"]),                                         # two letters: too short for the index
])
def test_search_matches_every_word_in_any_field(db, query, names):
    total, page = db.search_contacts(query, 50)
    assert total == len(names) and sorted(c.name for c in page) == names


def test_exact_name_comes_first(db):
    assert db.search_contacts("kevin chen")[1][0].name == "Kevin Chen"
    assert [c.name for c in db.search_contacts("kevin che")[1]] == ["Kevin Chen", "Kevin Cheng"]


@pytest.mark.parametrize("typo, name", [("Priyaa", "Priya Patel"), ("Jordon", "Jordan Kim"), ("Markus", "Marcus Reed")])
def test_a_typo_finds_the_closest_name(db, typo, name):
    assert db.search_contacts(typo)[0] == 0
    assert db.find_contacts(typo)[0].name == name


def test_nonsense_finds_nobody(db):
    assert db.find_contacts("zzz") == [] and db.find_contacts('a"b') == []


def test_count_and_pages(db):
    total, first = db.search_contacts("", 50)
    _, rest = db.search_contacts("", 100, 50)
    assert total == 120 and len(first) == 50 and len(rest) == 70
    assert {c.name for c in first}.isdisjoint(c.name for c in rest)


def test_index_follows_edits(db):
    db.upsert_contact("Priya Patel", "priya.p@globex.com")
    assert db.search_contacts("priya.p")[0] == 1 and db.search_contacts("priya@globex")[0] == 0


def test_old_database_is_indexed_on_upgrade(tmp_path):
    path = str(tmp_path / "old.db")
    seed_contacts(Database(path))
    old = Database(path)
    old.conn.executescript("DROP TABLE contacts_fts; PRAGMA user_version = 6;")  # as a v6 database was
    old.conn.close()
    assert Database(path).search_contacts("investor")[0] == 11


def test_contacts_api(tmp_path, monkeypatch):
    bot = Assistant.from_settings(Settings(cal_api_key="", db_path=str(tmp_path / "a.db")), model=ScriptedModel(script=[]))
    seed_contacts(bot.sched.db)
    monkeypatch.setattr(server, "assistant", lambda: bot)
    api = TestClient(server.app)
    body = api.get("/api/contacts", params={"q": "investor", "limit": 2}).json()
    assert body["total"] == bot.sched.db.search_contacts("investor")[0] > 2 and len(body["items"]) == 2 and body["closest"] == []
    assert api.get("/api/contacts", params={"q": "Priyaa"}).json()["closest"][0]["name"] == "Priya Patel"


def test_agent_counts_contacts(tmp_path):
    model = ScriptedModel(script=[])
    bot = Assistant.from_settings(Settings(cal_api_key="", db_path=str(tmp_path / "a.db")), model=model)
    seed_contacts(bot.sched.db)
    total = len(bot.sched.db.list_contacts())
    model.script.extend([AIMessage("", tool_calls=[call("list_contacts", {"limit": 5}, "c1")]),
                         AIMessage(f"You have {total} saved contacts.")])
    assert bot.send("t", "how many contacts do I have?")["reply"] == f"You have {total} saved contacts."
    result = next(m for m in model.seen[-1] if isinstance(m, ToolMessage)).content
    assert result.startswith(f"{total} saved contacts; showing 1-5 (more with offset=5):")


def test_lookup_says_when_it_only_has_close_names(tmp_path):
    model = ScriptedModel(script=[])
    bot = Assistant.from_settings(Settings(cal_api_key="", db_path=str(tmp_path / "a.db")), model=model)
    seed_contacts(bot.sched.db)
    model.script.extend([AIMessage("", tool_calls=[call("lookup_contact", {"name": "Priyaa"}, "c1")]),
                         AIMessage("Did you mean Priya Patel?")])
    bot.send("t", "book Priyaa tomorrow")
    result = next(m for m in model.seen[-1] if isinstance(m, ToolMessage)).content
    assert result.startswith("Nobody is named 'Priyaa'. Closest names") and "Priya Patel <priya@globex.com>" in result
