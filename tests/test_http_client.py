"""The real cal.com client, against a mocked transport: headers, versions, UTC, errors."""

import json
from datetime import UTC, datetime

import httpx
import pytest

from app.calcom import V_BOOKINGS_READ, V_BOOKINGS_WRITE, V_SLOTS, CalError, HttpCalClient

BOOKING = {
    "uid": "abc", "title": "Intro", "status": "accepted",
    "start": "2030-06-17T18:00:00.000Z", "end": "2030-06-17T18:30:00.000Z",
    "attendees": [{"name": "Jo", "email": "jo@example.com"}],
}


def client_with(handler):
    return HttpCalClient("cal_test", "https://api.cal.com/v2", transport=httpx.MockTransport(handler))


def test_create_booking_sends_utc_and_write_version():
    seen = {}

    def handler(req: httpx.Request):
        seen["version"] = req.headers["cal-api-version"]
        seen["auth"] = req.headers["authorization"]
        seen["body"] = json.loads(req.content)
        return httpx.Response(201, json={"status": "success", "data": BOOKING})

    b = client_with(handler).create_booking(
        7, datetime(2030, 6, 17, 18, 0, tzinfo=UTC), "Jo", "jo@example.com", "America/New_York", None
    )
    assert seen["version"] == V_BOOKINGS_WRITE
    assert seen["auth"] == "Bearer cal_test"
    assert seen["body"]["start"] == "2030-06-17T18:00:00Z"
    assert seen["body"]["attendee"] == {"name": "Jo", "email": "jo@example.com", "timeZone": "America/New_York"}
    assert b.uid == "abc" and b.minutes == 30


def test_list_bookings_follows_cursor():
    pages = [
        {"status": "success", "data": [BOOKING], "pagination": {"hasMore": True, "nextCursor": "p2"}},
        {"status": "success", "data": [{**BOOKING, "uid": "def"}], "pagination": {"hasMore": False}},
    ]
    versions = []

    def handler(req):
        versions.append(req.headers["cal-api-version"])
        return httpx.Response(200, json=pages.pop(0))

    out = client_with(handler).list_bookings(datetime(2030, 6, 17, tzinfo=UTC), datetime(2030, 6, 18, tzinfo=UTC))
    assert [b.uid for b in out] == ["abc", "def"]
    assert versions == [V_BOOKINGS_READ, V_BOOKINGS_READ]


def test_slots_accepts_both_response_shapes():
    def handler(req):
        assert req.headers["cal-api-version"] == V_SLOTS
        assert req.url.params["bookingUidToReschedule"] == "abc"
        return httpx.Response(200, json={"status": "success", "data": {
            "2030-06-17": [{"start": "2030-06-17T10:00:00.000-04:00"}, "2030-06-17T10:30:00.000-04:00"],
        }})

    slots = client_with(handler).free_slots(1, datetime(2030, 6, 17, tzinfo=UTC),
                                            datetime(2030, 6, 18, tzinfo=UTC), "abc")
    assert slots == [datetime(2030, 6, 17, 14, 0, tzinfo=UTC), datetime(2030, 6, 17, 14, 30, tzinfo=UTC)]


@pytest.mark.parametrize("status,match", [(401, "API key"), (429, "rate limit"), (400, "slot taken")])
def test_errors_become_readable_cal_errors(status, match):
    def handler(req):
        return httpx.Response(status, json={"status": "error", "error": {"message": "slot taken"}})

    with pytest.raises(CalError, match=match):
        client_with(handler).cancel_booking("abc", None)
