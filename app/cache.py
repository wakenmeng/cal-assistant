"""Local cache of cal.com bookings, kept in sync with cal.com.

CachedCalClient wraps the real client and implements the same CalClient interface, so the
Scheduler and tools don't know it's there.

- Reads of the event list (list_bookings) are served from the `bookings` table when the range
  is inside the last full sync and that sync is fresh (under `ttl`). Otherwise they go to
  cal.com and the result is written into the table (read-through).
- If cal.com is down, a read falls back to the cached rows rather than failing.
- Anything a write depends on stays live: free_slots and get_booking always call cal.com, so a
  stale cache can never make the assistant book a taken slot or touch a cancelled meeting.
- Our own writes update the table right after cal.com accepts them (write-through), so the
  calendar view reflects them immediately.
- sync() pulls a window (61 days back to 61 days ahead) and makes the table match cal.com in
  that window, including deleting rows cal.com no longer returns. start_background_sync() runs
  it on a timer. A production version would add cal.com webhooks to sync on change.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from app.calcom import Attendee, Booking, CalClient, CalError, EventType, parse_dt
from app.db import Database

log = logging.getLogger(__name__)

SYNC_BACK = timedelta(days=61)  # one day wider than the widest read (contact lookup, ±60 days)
SYNC_AHEAD = timedelta(days=61)


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="seconds")


class CachedCalClient:
    def __init__(self, inner: CalClient, db: Database, ttl: timedelta = timedelta(minutes=2),
                 clock: Callable[[], datetime] | None = None):
        self.inner = inner
        self.db = db
        self.ttl = ttl
        # Calendar time (frozen in evals). Freshness is measured with the wall clock.
        self.clock = clock or (lambda: datetime.now(UTC))
        self._sync_lock = threading.Lock()
        self._stop = threading.Event()
        # Our own writes, numbered. A list fetched before a write must not undo it in the table.
        self._seq = 0
        self._written: dict[str, int] = {}  # uid -> number of its last write
        self.hits = 0
        self.misses = 0

    def __getattr__(self, name):
        # Anything else (e.g. the demo calendar's seed/bookings) belongs to the wrapped client.
        return getattr(self.inner, name)

    # ---------- reads ----------

    def event_types(self) -> list[EventType]:
        return self.inner.event_types()

    def free_slots(self, event_type_id, after, before, reschedule_uid=None) -> list[datetime]:
        return self.inner.free_slots(event_type_id, after, before, reschedule_uid)  # always live

    def get_booking(self, uid: str) -> Booking:
        since = self._seq
        b = self.inner.get_booking(uid)  # always live: write checks depend on it
        self._upsert([b], since)
        return b

    def list_bookings(self, after: datetime, before: datetime) -> list[Booking]:
        if self._fresh_covers(after, before):
            self.hits += 1
            return self._query(after, before)
        self.misses += 1
        since = self._seq
        try:
            items = self.inner.list_bookings(after, before)
        except CalError:
            if self._covers(after, before):
                log.warning("cal.com unreachable; serving cached bookings")
                return self._query(after, before)
            raise
        self._replace_range(after, before, items, since)
        return items

    # ---------- writes: cal.com first, then the table ----------

    def create_booking(self, event_type_id, start, name, email, timezone, title) -> Booking:
        b = self.inner.create_booking(event_type_id, start, name, email, timezone, title)
        self._wrote(b.uid)
        self._upsert([b])
        return b

    def cancel_booking(self, uid, reason) -> None:
        self.inner.cancel_booking(uid, reason)
        self._set_status(uid, "cancelled")

    def reschedule_booking(self, uid, start, reason) -> Booking:
        b = self.inner.reschedule_booking(uid, start, reason)
        if b.uid != uid:
            self._set_status(uid, "cancelled")  # cal.com replaces the old booking
        self._wrote(b.uid)
        self._upsert([b])
        return b

    def set_location(self, uid, location) -> Booking:
        b = self.inner.set_location(uid, location)
        self._upsert([b])
        return b

    def add_guests(self, uid, guests) -> Booking:
        b = self.inner.add_guests(uid, guests)
        self._upsert([b])
        return b

    # ---------- sync ----------

    def sync(self) -> int:
        """Make the table match cal.com for the sync window. Returns the number of bookings."""
        now = self.clock()
        lo, hi = now - SYNC_BACK, now + SYNC_AHEAD
        with self._sync_lock:
            since = self._seq
            try:
                items = self.inner.list_bookings(lo, hi)
            except CalError as e:
                with self.db._tx() as c:
                    c.execute("INSERT INTO sync_state (id, last_error, last_error_at) VALUES (1, ?, ?) "
                              "ON CONFLICT (id) DO UPDATE SET last_error = excluded.last_error, "
                              "last_error_at = excluded.last_error_at", (str(e), _iso(datetime.now(UTC))))
                raise
            self._replace_range(lo, hi, items, since)
            with self.db._tx() as c:
                c.execute("INSERT INTO sync_state (id, window_start, window_end, synced_at, last_error) "
                          "VALUES (1, ?, ?, ?, NULL) ON CONFLICT (id) DO UPDATE SET "
                          "window_start = excluded.window_start, window_end = excluded.window_end, "
                          "synced_at = excluded.synced_at, last_error = NULL",
                          (_iso(lo), _iso(hi), _iso(datetime.now(UTC))))
        return len(items)

    def start_background_sync(self, every: timedelta = timedelta(seconds=60)) -> threading.Thread:
        def loop():
            while not self._stop.is_set():
                try:
                    n = self.sync()
                    log.info("synced %d bookings from cal.com", n)
                except Exception as e:  # noqa: BLE001 - keep the loop alive; error is in sync_state
                    log.warning("cal.com sync failed: %s", e)
                self._stop.wait(every.total_seconds())

        t = threading.Thread(target=loop, name="cal-sync", daemon=True)
        t.start()
        return t

    def stop(self) -> None:
        self._stop.set()

    def status(self) -> dict:
        with self.db.lock:
            r = self.db.conn.execute("SELECT * FROM sync_state WHERE id = 1").fetchone()
            n = self.db.conn.execute("SELECT count(*) FROM bookings").fetchone()[0]
        state = dict(r) if r else {}
        return {"cached_bookings": n, "hits": self.hits, "misses": self.misses, **state}

    # ---------- table helpers ----------

    def _state(self):
        with self.db.lock:
            return self.db.conn.execute("SELECT * FROM sync_state WHERE id = 1").fetchone()

    def _covers(self, after: datetime, before: datetime) -> bool:
        s = self._state()
        return bool(s and s["window_start"] and s["window_start"] <= _iso(after) and _iso(before) <= s["window_end"])

    def _fresh_covers(self, after: datetime, before: datetime) -> bool:
        s = self._state()
        if not (s and s["synced_at"]) or not self._covers(after, before):
            return False
        return datetime.now(UTC) - datetime.fromisoformat(s["synced_at"]) < self.ttl

    def _query(self, after: datetime, before: datetime) -> list[Booking]:
        # Same semantics as cal.com's afterStart/beforeEnd: starts after `after`, ends before `before`.
        with self.db.lock:
            rows = self.db.conn.execute(
                "SELECT * FROM bookings WHERE start_utc >= ? AND end_utc <= ? ORDER BY start_utc",
                (_iso(after), _iso(before))).fetchall()
        return [Booking(r["uid"], r["title"], parse_dt(r["start_utc"]), parse_dt(r["end_utc"]), r["status"],
                        [Attendee(a["name"], a["email"]) for a in json.loads(r["attendees"])], r["location"])
                for r in rows]

    def _row(self, b: Booking, now: str) -> tuple:
        return (b.uid, b.title, _iso(b.start), _iso(b.end), b.status,
                json.dumps([{"name": a.name, "email": a.email} for a in b.attendees]), b.location or "", now)

    def _wrote(self, uid: str) -> None:
        with self.db.lock:
            self._seq += 1
            self._written[uid] = self._seq

    def _upsert(self, items: list[Booking], since: int | None = None) -> None:
        """`since`: the write number when `items` were asked for. Anything we wrote after that is newer."""
        now = _iso(datetime.now(UTC))
        with self.db._tx() as c:
            if since is not None:
                items = [b for b in items if self._written.get(b.uid, 0) <= since]
            c.executemany(
                "INSERT INTO bookings (uid, title, start_utc, end_utc, status, attendees, location, synced_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (uid) DO UPDATE SET title = excluded.title, "
                "start_utc = excluded.start_utc, end_utc = excluded.end_utc, status = excluded.status, "
                "attendees = excluded.attendees, location = excluded.location, synced_at = excluded.synced_at",
                [self._row(b, now) for b in items])

    def _replace_range(self, after: datetime, before: datetime, items: list[Booking], since: int) -> None:
        """cal.com's answer for this range is the truth: upsert it and drop rows it no longer has,
        except for what we wrote after asking."""
        self._upsert(items, since)
        keep = {b.uid for b in items}
        with self.db._tx() as c:
            stale = [r[0] for r in c.execute(
                "SELECT uid FROM bookings WHERE start_utc >= ? AND end_utc <= ?", (_iso(after), _iso(before)))
                if r[0] not in keep and self._written.get(r[0], 0) <= since]
            c.executemany("DELETE FROM bookings WHERE uid = ?", [(u,) for u in stale])

    def _set_status(self, uid: str, status: str) -> None:
        self._wrote(uid)
        with self.db._tx() as c:
            c.execute("UPDATE bookings SET status = ?, synced_at = ? WHERE uid = ?",
                      (status, _iso(datetime.now(UTC)), uid))
