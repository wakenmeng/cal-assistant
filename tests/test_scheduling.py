import pytest

from app.scheduling import GuardError
from tests.conftest import DAY


def test_free_slots_skip_busy_times(sched):
    slots = [sched.local_iso(s) for s in sched.free_slots(sched.parse_day(DAY), sched.parse_day(DAY), 30)]
    assert f"{DAY}T09:00" not in slots  # Team sync
    assert f"{DAY}T09:30" in slots
    assert f"{DAY}T13:00" not in slots  # Investor call


def test_book_rejects_time_that_is_not_a_slot(sched):
    with pytest.raises(GuardError, match="not an open slot"):
        sched.check_book(f"{DAY}T13:00", 30, "Jo", "jo@example.com")
    with pytest.raises(GuardError, match="not an open slot"):
        sched.check_book(f"{DAY}T20:00", 30, "Jo", "jo@example.com")  # after hours


def test_book_needs_valid_email(sched):
    with pytest.raises(GuardError, match="valid email"):
        sched.check_book(f"{DAY}T14:00", 30, "Jo", "jo-at-example")


def test_book_rejects_past(sched):
    with pytest.raises(GuardError, match="past"):
        sched.check_book("2020-01-06T10:00", 30, "Jo", "jo@example.com")


def test_unknown_length(sched):
    with pytest.raises(GuardError, match="45-minute"):
        sched.check_book(f"{DAY}T14:00", 45, "Jo", "jo@example.com")


def test_book_preview_is_in_local_time(sched):
    p = sched.check_book(f"{DAY}T14:00", 30, "Jo", "jo@example.com")
    assert p["start"] == f"{DAY}T14:00" and p["end"] == f"{DAY}T14:30"
    assert "jo@example.com" in p["notice"]


def test_cancelled_booking_cannot_be_changed(sched, cal):
    uid = next(b.uid for b in cal.bookings.values() if b.title == "Investor call")
    sched.check_cancel(uid)
    cal.cancel_booking(uid, None)
    with pytest.raises(GuardError, match="already cancelled"):
        sched.check_cancel(uid)
    with pytest.raises(GuardError, match="already cancelled"):
        sched.check_reschedule(uid, f"{DAY}T16:30")


def test_reschedule_can_reuse_own_slot_neighbourhood(sched, cal):
    uid = next(b.uid for b in cal.bookings.values() if b.title == "Design review")
    p = sched.check_reschedule(uid, f"{DAY}T16:30")
    assert p["from"] == f"{DAY}T15:00" and p["start"] == f"{DAY}T16:30"
    with pytest.raises(GuardError, match="same as the current"):
        sched.check_reschedule(uid, f"{DAY}T15:00")


def test_unknown_booking(sched):
    with pytest.raises(GuardError, match="not found"):
        sched.check_cancel("nope")


def test_time_given_in_another_zone_is_converted(sched):
    # Owner is in New York; 11:00 Los Angeles is 14:00 New York.
    p = sched.check_book(f"{DAY}T11:00", 30, "Jo", "jo@example.com", timezone="America/Los_Angeles")
    assert p["start"] == f"{DAY}T14:00"
    with pytest.raises(GuardError, match="Unknown time zone"):
        sched.check_book(f"{DAY}T11:00", 30, "Jo", "jo@example.com", timezone="Mars/Olympus")
