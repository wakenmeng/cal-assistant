"""Local bookings cache: served from the table when fresh, synced from cal.com, never trusted
for writes."""

from datetime import UTC, datetime, timedelta

import pytest

from app.cache import CachedCalClient
from app.calcom import Attendee, CalError
from app.db import Database
from app.scheduling import GuardError, Scheduler
from tests.conftest import DAY, TZ

NOW = datetime(2030, 6, 10, 12, 0, tzinfo=UTC)
LO, HI = datetime(2030, 6, 17, tzinfo=UTC), datetime(2030, 6, 18, 12, tzinfo=UTC)


class Counting:
    """Wraps the fake calendar, counts list calls, can simulate an outage."""

    def __init__(self, inner):
        self.inner, self.list_calls, self.down = inner, 0, False

    def list_bookings(self, after, before):
        if self.down:
            raise CalError("cal.com is unreachable: ConnectError")
        self.list_calls += 1
        return self.inner.list_bookings(after, before)

    def __getattr__(self, name):
        return getattr(self.inner, name)


@pytest.fixture
def cached(cal):
    remote = Counting(cal)
    return CachedCalClient(remote, Database(), clock=lambda: NOW), remote


def titles(items):
    return sorted(b.title for b in items)


def test_reads_come_from_the_table_after_sync(cached):
    cache, remote = cached
    assert cache.sync() == 3
    calls = remote.list_calls
    assert titles(cache.list_bookings(LO, HI)) == ["Design review", "Investor call", "Team sync"]
    assert remote.list_calls == calls and cache.hits == 1


def test_outside_changes_show_up_after_the_next_sync(cached, cal):
    cache, _ = cached
    cache.sync()
    added = cal.seed("Booked on cal.com", datetime(2030, 6, 17, 11, 0), 30, Attendee("Kim", "kim@example.com"))
    gone = next(u for u, b in cal.bookings.items() if b.title == "Team sync")
    del cal.bookings[gone]  # deleted upstream
    assert "Booked on cal.com" not in titles(cache.list_bookings(LO, HI))  # still the cached copy
    cache.sync()
    after = titles(cache.list_bookings(LO, HI))
    assert "Booked on cal.com" in after and "Team sync" not in after and added.uid


def test_stale_cache_never_allows_a_bad_write(cached, cal):
    cache, _ = cached
    cache.sync()
    sched = Scheduler(cache, TZ, clock=lambda: NOW)
    cal.seed("Taken on cal.com", datetime(2030, 6, 17, 11, 0), 30, Attendee("Kim", "kim@example.com"))
    with pytest.raises(GuardError, match="not an open slot"):  # free_slots is always live
        sched.check_book(f"{DAY}T11:00", 30, "Jo", "jo@example.com")


def test_writes_update_the_table_immediately(cached):
    cache, remote = cached
    cache.sync()
    sched = Scheduler(cache, TZ, clock=lambda: NOW)
    et = sched.event_type_for(30)
    new = cache.create_booking(et.id, sched.parse_local(f"{DAY}T11:00"), "Jo", "jo@example.com", TZ, None)
    moved = cache.reschedule_booking(new.uid, sched.parse_local(f"{DAY}T16:00"), None)
    calls = remote.list_calls
    rows = {b.uid: b.status for b in cache.list_bookings(LO, HI)}
    assert remote.list_calls == calls  # served from the table
    assert rows[new.uid] == "cancelled" and rows[moved.uid] == "accepted"
    cache.cancel_booking(moved.uid, None)
    assert {b.uid: b.status for b in cache.list_bookings(LO, HI)}[moved.uid] == "cancelled"


def test_outage_falls_back_to_cached_rows(cached):
    cache, remote = cached
    cache.sync()
    cache.ttl = timedelta(0)  # force a live read
    remote.down = True
    assert len(cache.list_bookings(LO, HI)) == 3
    with pytest.raises(CalError):
        cache.sync()
    assert "unreachable" in cache.status()["last_error"]


def test_reads_outside_the_window_go_live_and_are_stored(cached):
    cache, remote = cached
    far = datetime(2031, 1, 1, tzinfo=UTC)
    assert cache.list_bookings(far, far + timedelta(days=1)) == []
    assert remote.list_calls == 1 and cache.misses == 1
