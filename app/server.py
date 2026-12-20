"""HTTP API for the web UI.

POST /api/chat      {thread_id, message, amend?}   -> {reply, pending, run_id}
POST /api/decision  {thread_id, approve, reason?, pending_id?} -> {reply, pending, run_id, done}
POST /api/stream    either body above -> NDJSON: {"step": tool}* then {"result": ...} or {"error": ...}
POST /api/voice                                    -> {key, model, config}: a short-lived key for live voice
GET  /api/thread?thread_id=...                     -> conversation so far, for reloads
GET  /api/day?date=YYYY-MM-DD                      -> events that day (local time)
GET  /api/contacts?q=&limit=&offset=               -> {total, items}: saved contacts, a page at a time
POST /api/feedback  {run_id, score, comment?}      -> thumbs up/down on a reply
"""

from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import telemetry, voice
from app.calcom import CalError, CalUnknown
from app.config import get_settings
from app.runtime import Assistant, TurnCancelled
from app.scheduling import GuardError

telemetry.setup()  # metrics always; traces to Langfuse when LANGFUSE_* keys are set
app = FastAPI(title="cal.com assistant")
app.include_router(telemetry.router)  # /metrics, /monitor, /api/monitor


@app.on_event("shutdown")
def _flush_traces():
    telemetry.flush()


@app.middleware("http")
async def always_current(request: Request, call_next):
    """Browsers re-check the page and scripts each load (a cheap 304), so an update is never half applied."""
    response = await call_next(request)
    response.headers.setdefault("Cache-Control", "no-cache")
    return response


log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"


def _mock_available() -> bool:
    try:
        import mockcal.transport  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


# test: the mock cal.com with demo data, chosen by the header X-Cal-Mode: test. Never falls back
# to live: an unknown mode is a 400, and a test mode that can't start is a 503.
MODES = ("live", "test") if _mock_available() else ("live",)
_mode: ContextVar[str] = ContextVar("cal_mode", default="live")
_build_lock = threading.Lock()


@app.middleware("http")
async def pick_mode(request: Request, call_next):
    """The page's test-mode switch sends X-Cal-Mode on every API call."""
    asked = request.headers.get("x-cal-mode", "live").strip().lower() or "live"
    if asked not in MODES:
        return JSONResponse({"detail": f"Unknown or unavailable mode {asked!r}. Modes: {', '.join(MODES)}."},
                            status_code=400)
    _mode.set(asked)
    return await call_next(request)


def assistant(mode: str | None = None) -> Assistant:
    mode = mode or _mode.get()
    with _build_lock:  # two first requests at once must not build two of them
        try:
            return _build(mode)
        except Exception as e:
            if mode == "live":
                raise
            log.exception("test mode failed to start")
            raise HTTPException(503, "Test mode could not start.") from e


@lru_cache
def _build(mode: str) -> Assistant:
    a = Assistant.from_settings(get_settings(), test_mode=mode == "test")
    if mode == "live":
        telemetry.watch_cache(a.sched.client)  # the bookings cache, for /metrics and /monitor
    return a


class ChatIn(BaseModel):
    thread_id: str
    message: str
    amend: bool = False  # the user kept talking: redo the last turn with this fuller message
    about: str | None = None  # booking id of a meeting attached from the panel


class DecisionIn(BaseModel):
    thread_id: str
    approve: bool
    reason: str | None = None
    pending_id: str | None = None


class FeedbackIn(BaseModel):
    run_id: str
    score: int  # 1 = good, 0 = bad
    comment: str | None = None


@app.get("/api/info")
def info():
    s = get_settings()
    mode = _mode.get()
    calendar = "mock" if mode == "test" else "demo" if s.use_fake_calendar else "cal.com"
    return {"timezone": s.user_timezone, "calendar": calendar, "model": s.model,
            "voice": voice.available(), "mode": mode, "modes": list(MODES)}


@app.post("/api/chat")
def chat(body: ChatIn):
    return assistant().send(body.thread_id, body.message, amend=body.amend, about=body.about)


@app.post("/api/decision")
def decision(body: DecisionIn):
    out = assistant().decide(body.thread_id, body.approve, body.reason, body.pending_id)
    if not out.get("stale"):  # a late or double click is not a decision
        telemetry.record_decision(body.approve, _mode.get())
    return out


@app.post("/api/stream")
def stream(body: DecisionIn | ChatIn):
    """Same work as /api/chat and /api/decision, plus a line for each tool as it starts and for each
    scene the panel should show."""
    q: queue.Queue = queue.Queue()
    bot = assistant()  # picked here: the worker thread below doesn't see this request's mode

    def work():
        try:
            step = lambda name: q.put({"step": name})
            scene = lambda s: q.put({"scene": s})
            if isinstance(body, ChatIn):
                out = bot.send(body.thread_id, body.message, step, body.amend, scene, body.about)
            else:
                out = bot.decide(body.thread_id, body.approve, body.reason, body.pending_id, step, scene)
                if not out.get("stale"):
                    telemetry.record_decision(body.approve, bot.mode)
            q.put({"result": out})
        except TurnCancelled:
            q.put({"cancelled": True})
        except Exception:
            log.exception("agent run failed")
            q.put({"error": "The assistant hit an error."})

    # A plain thread: the run finishes even if the browser goes away, and /api/thread shows the result.
    threading.Thread(target=work, daemon=True).start()

    def lines():
        while True:
            item = q.get()
            yield json.dumps(item) + "\n"
            if "step" not in item and "scene" not in item:
                return

    return StreamingResponse(lines(), media_type="application/x-ndjson")


@app.post("/api/voice")
async def voice_session():
    """Start live voice: a short-lived client key and the session config for the browser's Agents SDK."""
    if not voice.available():
        raise HTTPException(503, "Live voice needs OPENAI_API_KEY.")
    bot = assistant()
    try:
        return await run_in_threadpool(voice.client_key, get_settings(), bot.sched)
    except voice.VoiceError as e:
        log.warning("%s", e)
        raise HTTPException(502, "Live voice could not start.") from e


@app.get("/api/thread")
def thread(thread_id: str):
    return assistant().history(thread_id)


@app.get("/api/contacts")
def contacts(q: str = "", limit: int = 20, offset: int = 0):
    """Saved contacts matching every word of q (name, email or role); with none, the closest names."""
    db = assistant().sched.db
    total, page = db.search_contacts(q, min(max(limit, 1), 100), max(offset, 0))
    close = db.closest_contacts(q) if not total and q.strip() else []
    item = lambda c: {"name": c.name, "email": c.email, "role": c.role, "phone": c.phone}  # noqa: E731
    return {"total": total, "items": [item(c) for c in page], "closest": [item(c) for c in close]}


@app.get("/api/day")
def day(date: str):
    try:
        return assistant().day(date)
    except GuardError as e:
        raise HTTPException(400, str(e)) from e
    except CalError as e:
        raise HTTPException(502, str(e)) from e


class SceneIn(BaseModel):
    name: str
    params: dict


@app.post("/api/scene")
def scene(body: SceneIn):
    try:
        return assistant().scene(body.name, body.params)
    except (GuardError, TypeError, ValueError) as e:
        raise HTTPException(400, str(e)) from e
    except CalError as e:
        raise HTTPException(502, str(e)) from e


class EditIn(BaseModel):
    """Changes made by hand on the panel. Only what is set changes."""
    thread_id: str | None = None
    start: str | None = None  # YYYY-MM-DDTHH:MM in the owner's zone
    location: str | None = None
    guests: list[dict] | None = None  # people to add: {name?, email}
    message: str | None = None  # sent to the guests with a new time


class CancelIn(BaseModel):
    thread_id: str | None = None
    message: str | None = None


def _by_hand(uid: str, body: BaseModel, **kw) -> dict:
    try:
        return assistant().edit_meeting(uid, **body.model_dump(), **kw)
    except GuardError as e:
        raise HTTPException(400, str(e)) from e
    except CalUnknown as e:  # it may have happened
        raise HTTPException(504, str(e)) from e
    except CalError as e:
        raise HTTPException(502, str(e)) from e


@app.post("/api/meeting/{uid}")
def edit_meeting(uid: str, body: EditIn):
    return _by_hand(uid, body)


@app.post("/api/meeting/{uid}/cancel")
def cancel_meeting(uid: str, body: CancelIn):
    return _by_hand(uid, body, cancel=True)


@app.post("/api/feedback")
def feedback(body: FeedbackIn):
    record = {"run_id": body.run_id, "score": body.score, "comment": body.comment, "ts": time.time()}
    path = assistant().data_dir / "feedback.jsonl"
    with path.open("a") as f:
        f.write(json.dumps(record) + "\n")
    telemetry.score_feedback(body.run_id, body.score > 0, body.comment)  # Langfuse score, if tracing is on
    return {"ok": True}


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
