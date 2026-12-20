"""The assistant's own records, in plain SQLite tables.

cal.com stays the source of truth for meetings. This database holds what cal.com doesn't:
the owner's settings, their contacts, free-text notes, and a log of every write the agent
ran. Tools read and write these tables through typed methods; the model never writes SQL
and never decides by itself what a contact's email is.

Conversation history lives elsewhere (LangGraph's checkpointer, data/assistant.db).
"""

from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

SCHEMA_VERSION = 7  # v7: contacts_fts search index. v6: actions also logs set_availability. v5: actions also logs edit_meeting. v4: cards (new table only). v2: bookings cache + sync_state (new tables only). v3: contacts.phone, .cal_username

SCHEMA = """
CREATE TABLE IF NOT EXISTS owner (
    id                       INTEGER PRIMARY KEY CHECK (id = 1),   -- single owner per deployment
    name                     TEXT,
    email                    TEXT,
    timezone                 TEXT NOT NULL,
    day_start_hour           INTEGER CHECK (day_start_hour BETWEEN 0 AND 23),
    day_end_hour             INTEGER CHECK (day_end_hour BETWEEN 1 AND 24),
    default_duration_minutes INTEGER NOT NULL DEFAULT 30 CHECK (default_duration_minutes > 0),
    updated_at               TEXT NOT NULL,
    CHECK (day_start_hour IS NULL OR day_end_hour IS NULL OR day_start_hour < day_end_hour)
);

CREATE TABLE IF NOT EXISTS contacts (
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    name_key   TEXT NOT NULL UNIQUE,            -- lower-cased, single-spaced name
    email      TEXT NOT NULL CHECK (email LIKE '%_@_%._%'),
    role       TEXT,                            -- "cofounder", "candidate", ...
    source     TEXT NOT NULL CHECK (source IN ('user', 'booking')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    phone      TEXT,
    cal_username TEXT                           -- their public cal.com page, to read when they are free
);
CREATE INDEX IF NOT EXISTS contacts_email ON contacts (lower(email));

CREATE TABLE IF NOT EXISTS contact_email_changes (
    id         INTEGER PRIMARY KEY,
    contact_id INTEGER NOT NULL REFERENCES contacts (id) ON DELETE CASCADE,
    old_email  TEXT NOT NULL,
    new_email  TEXT NOT NULL,
    changed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cards (               -- answered confirm cards, so a reload can show what was asked
    call_id  TEXT PRIMARY KEY,                   -- the tool call the card asked about
    action   TEXT NOT NULL,                      -- JSON: {tool, args, preview}
    approved INTEGER NOT NULL CHECK (approved IN (0, 1)),
    at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notes (
    id         INTEGER PRIMARY KEY,
    text       TEXT NOT NULL CHECK (length(text) BETWEEN 1 AND 300),
    created_at TEXT NOT NULL,
    deleted_at TEXT                              -- soft delete keeps the history
);

CREATE TABLE IF NOT EXISTS actions (
    id          INTEGER PRIMARY KEY,
    at          TEXT NOT NULL,
    thread_id   TEXT,
    tool        TEXT NOT NULL CHECK (tool IN ('book_meeting', 'cancel_meeting', 'reschedule_meeting', 'edit_meeting', 'set_availability')),
    args        TEXT NOT NULL,                   -- JSON
    ok          INTEGER NOT NULL CHECK (ok IN (0, 1)),
    result      TEXT NOT NULL,
    booking_uid TEXT
);
CREATE INDEX IF NOT EXISTS actions_at ON actions (at);

-- Local copy of cal.com bookings (app/cache.py). cal.com stays the source of truth: this is
-- refreshed by sync and by our own writes, and never used to decide whether a write is allowed.
CREATE TABLE IF NOT EXISTS bookings (
    uid       TEXT PRIMARY KEY,
    title     TEXT NOT NULL,
    start_utc TEXT NOT NULL,                     -- ISO 8601, UTC, sortable
    end_utc   TEXT NOT NULL,
    status    TEXT NOT NULL,                     -- accepted | cancelled | pending | ...
    attendees TEXT NOT NULL,                     -- JSON [{"name", "email"}]
    location  TEXT NOT NULL DEFAULT '',
    synced_at TEXT NOT NULL,
    CHECK (end_utc > start_utc)
);
CREATE INDEX IF NOT EXISTS bookings_start ON bookings (start_utc);

CREATE TABLE IF NOT EXISTS sync_state (
    id           INTEGER PRIMARY KEY CHECK (id = 1),
    window_start TEXT,                           -- range the last full sync covered
    window_end   TEXT,
    synced_at    TEXT,                           -- when it finished
    last_error   TEXT,
    last_error_at TEXT
);

-- Search over contacts (SQLite FTS5, trigram: matches any 3+ letters of a name, email or role, in any
-- order of words). It mirrors the contacts table through the triggers below.
CREATE VIRTUAL TABLE IF NOT EXISTS contacts_fts USING fts5 (
    name, email, role, content = 'contacts', content_rowid = 'id', tokenize = 'trigram'
);
CREATE TRIGGER IF NOT EXISTS contacts_fts_insert AFTER INSERT ON contacts BEGIN
    INSERT INTO contacts_fts (rowid, name, email, role) VALUES (new.id, new.name, new.email, new.role);
END;
CREATE TRIGGER IF NOT EXISTS contacts_fts_delete AFTER DELETE ON contacts BEGIN
    INSERT INTO contacts_fts (contacts_fts, rowid, name, email, role) VALUES ('delete', old.id, old.name, old.email, old.role);
END;
CREATE TRIGGER IF NOT EXISTS contacts_fts_update AFTER UPDATE ON contacts BEGIN
    INSERT INTO contacts_fts (contacts_fts, rowid, name, email, role) VALUES ('delete', old.id, old.name, old.email, old.role);
    INSERT INTO contacts_fts (rowid, name, email, role) VALUES (new.id, new.name, new.email, new.role);
END;
"""

MAX_NOTES = 30


def name_key(name: str) -> str:
    return " ".join(name.lower().split())


def utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@dataclass
class Contact:
    id: int
    name: str
    email: str
    role: str | None
    source: str
    phone: str | None = None
    cal_username: str | None = None


@dataclass
class Owner:
    timezone: str
    name: str | None
    email: str | None
    day_start_hour: int | None
    day_end_hour: int | None
    default_duration_minutes: int


class Database:
    """Typed access to the tables above. One connection, guarded by a lock, so FastAPI's worker
    threads and the agent's tool calls can share it."""

    def __init__(self, path: str = ":memory:"):
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        if path != ":memory:":
            self.conn.execute("PRAGMA journal_mode = WAL")
        self.lock = threading.RLock()
        with self.lock:
            version = self.conn.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise RuntimeError(f"Database schema v{version} is newer than this code (v{SCHEMA_VERSION}).")
            self.conn.executescript(SCHEMA)
            if 1 <= version < 3:
                self.conn.execute("ALTER TABLE contacts ADD COLUMN phone TEXT")
                self.conn.execute("ALTER TABLE contacts ADD COLUMN cal_username TEXT")
            if 1 <= version < 6:  # SQLite can't change a CHECK, so the table is rebuilt with its rows
                self.conn.executescript(f"""
                    BEGIN IMMEDIATE;
                    ALTER TABLE actions RENAME TO actions_old;
                    DROP INDEX actions_at;
                    {SCHEMA[SCHEMA.index("CREATE TABLE IF NOT EXISTS actions"):SCHEMA.index("-- Local copy of cal.com")]}
                    INSERT INTO actions SELECT * FROM actions_old;
                    DROP TABLE actions_old;
                    PRAGMA user_version = {SCHEMA_VERSION};
                    COMMIT;""")
            if 1 <= version < 7:  # index the contacts saved before the search table existed
                self.conn.execute("INSERT INTO contacts_fts (contacts_fts) VALUES ('rebuild')")
            self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _tx(self):
        return _Tx(self)

    # ---------- owner ----------

    def ensure_owner(self, timezone: str, name: str | None = None, email: str | None = None) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT INTO owner (id, timezone, name, email, updated_at) VALUES (1, ?, ?, ?, ?) "
                "ON CONFLICT (id) DO UPDATE SET timezone = excluded.timezone, "
                "name = coalesce(excluded.name, owner.name), email = coalesce(excluded.email, owner.email)",
                (timezone, name, email, utcnow()),
            )

    def owner(self) -> Owner | None:
        with self.lock:
            r = self.conn.execute("SELECT * FROM owner WHERE id = 1").fetchone()
        if r is None:
            return None
        return Owner(r["timezone"], r["name"], r["email"], r["day_start_hour"], r["day_end_hour"],
                     r["default_duration_minutes"])

    def set_working_hours(self, start_hour: int | None, end_hour: int | None) -> None:
        """None clears a bound. Raises ValueError on an impossible range (the CHECK enforces it too)."""
        if start_hour is not None and not 0 <= start_hour <= 23:
            raise ValueError("start hour must be 0-23")
        if end_hour is not None and not 1 <= end_hour <= 24:
            raise ValueError("end hour must be 1-24")
        if start_hour is not None and end_hour is not None and start_hour >= end_hour:
            raise ValueError("start hour must be before end hour")
        with self._tx() as c:
            c.execute("UPDATE owner SET day_start_hour = ?, day_end_hour = ?, updated_at = ? WHERE id = 1",
                      (start_hour, end_hour, utcnow()))

    def working_hours(self) -> tuple[int | None, int | None]:
        o = self.owner()
        return (o.day_start_hour, o.day_end_hour) if o else (None, None)

    # ---------- contacts ----------

    def upsert_contact(self, name: str, email: str, role: str | None = None, source: str = "user",
                       phone: str | None = None, cal_username: str | None = None) -> tuple[Contact, str | None]:
        """Insert or update by name. Returns the contact and the previous email if it changed.

        A contact the user named explicitly (source 'user') is never overwritten by one inferred
        from a booking."""
        key, email = name_key(name), email.strip()
        now = utcnow()
        with self._tx() as c:
            old = c.execute("SELECT * FROM contacts WHERE name_key = ?", (key,)).fetchone()
            if old is None:
                c.execute("INSERT INTO contacts (name, name_key, email, role, source, created_at, updated_at, "
                          "phone, cal_username) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                          (name.strip(), key, email, role, source, now, now, phone, cal_username))
                changed = None
            else:
                if source == "booking" and old["source"] == "user":
                    return self._contact(old), None
                changed = old["email"] if old["email"].lower() != email.lower() else None
                c.execute("UPDATE contacts SET name = ?, email = ?, role = coalesce(?, role), "
                          "phone = coalesce(?, phone), cal_username = coalesce(?, cal_username), "
                          "source = CASE WHEN ? = 'user' THEN 'user' ELSE source END, updated_at = ? WHERE id = ?",
                          (name.strip(), email, role, phone, cal_username, source, now, old["id"]))
                if changed:
                    c.execute("INSERT INTO contact_email_changes (contact_id, old_email, new_email, changed_at) "
                              "VALUES (?, ?, ?, ?)", (old["id"], old["email"], email, now))
            row = c.execute("SELECT * FROM contacts WHERE name_key = ?", (key,)).fetchone()
        return self._contact(row), changed

    def get_contact(self, name: str) -> Contact | None:
        with self.lock:
            r = self.conn.execute("SELECT * FROM contacts WHERE name_key = ?", (name_key(name),)).fetchone()
        return self._contact(r) if r else None

    def find_contacts(self, query: str, limit: int = 5) -> list[Contact]:
        """Contacts matching every word of the query (name, email or role); if none do, the closest
        names, so a typo still finds the person."""
        found = self.search_contacts(query, limit)[1]
        return found or self.closest_contacts(query, limit)

    def search_contacts(self, query: str = "", limit: int = 20, offset: int = 0) -> tuple[int, list[Contact]]:
        """(how many match, one page of them). Every word must appear in the name, email or role; an
        exact name comes first, then names starting with the query, then A to Z. No query: everyone."""
        words = name_key(query).split()
        where, args = [], []
        long_words = [w for w in words if len(w) >= 3]
        if long_words:  # trigram index; quoted so punctuation in an email isn't read as FTS syntax
            where.append("c.id IN (SELECT rowid FROM contacts_fts WHERE contacts_fts MATCH ?)")
            args.append(" ".join('"' + w.replace('"', '""') + '"' for w in long_words))
        for w in words:
            if len(w) < 3:  # too short for trigrams
                like = "%" + w.replace("%", r"\%").replace("_", r"\_") + "%"
                where.append("(c.name_key LIKE ? ESCAPE '\\' OR lower(c.email) LIKE ? ESCAPE '\\' "
                             "OR lower(coalesce(c.role, '')) LIKE ? ESCAPE '\\')")
                args += [like, like, like]
        cond = " AND ".join(where) or "1"
        key = " ".join(words)
        with self.lock:
            total = self.conn.execute(f"SELECT count(*) FROM contacts c WHERE {cond}", args).fetchone()[0]
            rows = self.conn.execute(
                f"SELECT c.* FROM contacts c WHERE {cond} "
                "ORDER BY (c.name_key = ?) DESC, (c.name_key LIKE ? || '%') DESC, c.name_key LIMIT ? OFFSET ?",
                [*args, key, key, max(1, limit), max(0, offset)]).fetchall()
        return total, [self._contact(r) for r in rows]

    def closest_contacts(self, query: str, limit: int = 5, cutoff: int = 80) -> list[Contact]:
        """Names that look like the query (RapidFuzz), best first: "Priyaa" finds Priya Patel."""
        from rapidfuzz import fuzz, utils

        q = utils.default_process(query)
        if len(q) < 3:
            return []

        def score(name: str) -> float:  # the whole name, or any one word of it ("Jordon" ~ Jordan)
            n = utils.default_process(name)
            return max(fuzz.ratio(q, w) for w in [n, *n.split()])

        scored = sorted(((score(c.name), c) for c in self.list_contacts()), key=lambda x: -x[0])
        return [c for s, c in scored if s >= cutoff][:limit]

    def list_contacts(self) -> list[Contact]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM contacts ORDER BY name_key").fetchall()
        return [self._contact(r) for r in rows]

    @staticmethod
    def _contact(r: sqlite3.Row) -> Contact:
        return Contact(r["id"], r["name"], r["email"], r["role"], r["source"], r["phone"], r["cal_username"])

    # ---------- notes ----------

    def add_note(self, text: str) -> int:
        """Idempotent: the same text again (e.g. a turn re-run after the user amended it) returns
        the existing note instead of adding a duplicate."""
        text = text.strip()
        with self._tx() as c:
            same = c.execute("SELECT id FROM notes WHERE deleted_at IS NULL AND lower(text) = lower(?)",
                             (text,)).fetchone()
            if same:
                return same["id"]
            n = c.execute("SELECT count(*) FROM notes WHERE deleted_at IS NULL").fetchone()[0]
            if n >= MAX_NOTES:
                raise ValueError(f"Memory is full ({MAX_NOTES} notes).")
            return c.execute("INSERT INTO notes (text, created_at) VALUES (?, ?)", (text, utcnow())).lastrowid

    def delete_note(self, note_id: int) -> bool:
        with self._tx() as c:
            cur = c.execute("UPDATE notes SET deleted_at = ? WHERE id = ? AND deleted_at IS NULL",
                            (utcnow(), note_id))
            return cur.rowcount == 1

    def notes(self) -> list[tuple[int, str]]:
        with self.lock:
            rows = self.conn.execute("SELECT id, text FROM notes WHERE deleted_at IS NULL ORDER BY id").fetchall()
        return [(r["id"], r["text"]) for r in rows]

    # ---------- answered confirm cards ----------

    def save_cards(self, cards: dict[str, dict], approved: bool) -> None:
        with self._tx() as c:
            c.executemany("INSERT OR REPLACE INTO cards (call_id, action, approved, at) VALUES (?, ?, ?, ?)",
                          [(k, json.dumps(v), int(approved), utcnow()) for k, v in cards.items()])

    def approve_cards(self, call_ids: list[str]) -> None:
        with self._tx() as c:
            c.executemany("UPDATE cards SET approved = 1 WHERE call_id = ?", [(i,) for i in call_ids])

    def get_cards(self, call_ids: list[str]) -> list[dict]:
        marks = ",".join("?" * len(call_ids))
        with self.lock:
            rows = self.conn.execute(f"SELECT * FROM cards WHERE call_id IN ({marks})", call_ids).fetchall()
        by_id = {r["call_id"]: json.loads(r["action"]) | {"approved": bool(r["approved"])} for r in rows}
        return [by_id[i] for i in call_ids if i in by_id]

    # ---------- action log ----------

    def log_action(self, tool: str, args: dict[str, Any], ok: bool, result: str,
                   thread_id: str | None = None, booking_uid: str | None = None) -> None:
        with self._tx() as c:
            c.execute("INSERT INTO actions (at, thread_id, tool, args, ok, result, booking_uid) "
                      "VALUES (?, ?, ?, ?, ?, ?, ?)",
                      (utcnow(), thread_id, tool, json.dumps(args, sort_keys=True), int(ok), result, booking_uid))

    def actions(self, limit: int = 100) -> list[dict]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM actions ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) | {"args": json.loads(r["args"]), "ok": bool(r["ok"])} for r in rows]


class _Tx:
    """BEGIN IMMEDIATE ... COMMIT under the connection lock; ROLLBACK on error."""

    def __init__(self, db: Database):
        self.db = db

    def __enter__(self) -> sqlite3.Connection:
        self.db.lock.acquire()
        self.db.conn.execute("BEGIN IMMEDIATE")
        return self.db.conn

    def __exit__(self, exc_type, exc, tb):
        try:
            self.db.conn.execute("ROLLBACK" if exc_type else "COMMIT")
        finally:
            self.db.lock.release()
        return False
