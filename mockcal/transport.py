"""Run the mock cal.com inside this process: an httpx transport that hands each request to the
mock's FastAPI app. The real HttpCalClient (and the cache and sync on top) then talks HTTP to the
mock with no port, no second process and no network. Used by the app's test mode and the tests.
"""

import httpx
from starlette.testclient import TestClient

from mockcal.server import app, state

BASE_URL = "http://mockcal.local/v2"
API_KEY = "cal_test_mock"


def via(client: TestClient) -> httpx.MockTransport:
    def handle(req: httpx.Request) -> httpx.Response:
        r = client.request(req.method, str(req.url), headers=dict(req.headers), content=req.content)
        return httpx.Response(r.status_code, headers={"content-type": r.headers.get("content-type", "")},
                              content=r.content)
    return httpx.MockTransport(handle)


def in_process() -> httpx.MockTransport:
    return via(TestClient(app, base_url="http://mockcal.local"))


def start_demo(timezone: str) -> int:
    """Fresh mock state in the owner's time zone, with the demo meetings. Returns how many."""
    from mockcal.server import load_demo
    state.reset(timezone=timezone)
    return load_demo()
