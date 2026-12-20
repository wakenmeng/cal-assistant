"""Wires settings, cal.com client, persistence and the agent together, and turns
LangGraph results into a small JSON shape for the UI and CLI."""

from __future__ import annotations

import json
from datetime import timedelta
import re
import sqlite3
import threading
import uuid
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage, HumanMessage, RemoveMessage, ToolMessage
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph.message import REMOVE_ALL_MESSAGES
from langgraph.types import Command

from app.agent import ANSWERED_IN_WORDS, build_agent, seed_demo, seed_demo_contacts
from app.cache import CachedCalClient
from app.calcom import CalError, FakeCalClient, HttpCalClient
from app.config import Settings
from app.db import Database
from app.display import Display
from app.scheduling import GuardError, Scheduler

WRITE_TOOLS = ("book_meeting", "cancel_meeting", "reschedule_meeting", "set_availability")


class StepCallback(BaseCallbackHandler):
    """Reports each tool the agent starts, so the UI can show real progress, and the scene a finished
    tool has for the panel, so the panel moves before the reply is written."""

    def __init__(self, on_step: Callable[[str], None] | None, on_scene: Callable[[dict], None] | None = None):
        self.on_step = on_step or (lambda name: None)
        self.on_scene = on_scene

    def on_tool_end(self, output, **kwargs):
        if self.on_scene and (scene := scene_of(output)):
            self.on_scene(scene)

    def on_tool_start(self, serialized, input_str, **kwargs):
        self.on_step((serialized or {}).get("name") or kwargs.get("name") or "")


class TurnCancelled(Exception):
    """The user kept talking, so this turn was dropped in favour of a fuller one."""


@dataclass
class Turn:
    before: list  # the conversation when the turn began
    said: str = ""  # what the user had said when it began
    cancel: threading.Event = field(default_factory=threading.Event)


def _writes(messages: list, before: list) -> list[ToolMessage]:
    """Calendar writes that ran after `before`. Calls the guard refused (status "error") never ran."""
    seen = {m.id for m in before}
    return [m for m in messages if isinstance(m, ToolMessage) and m.name in WRITE_TOOLS and m.id not in seen
            and m.status != "error"]


def _rest(text: str, said: str) -> str:
    """The words added since `said` (an amended message repeats the whole utterance)."""
    return text[len(said):].strip() or text if text.startswith(said) else text


def scene_of(m) -> dict | None:
    a = getattr(m, "artifact", None)
    return a if isinstance(a, dict) and "name" in a and "params" in a else None


def offer_of(m) -> list[str] | None:
    """The times of an offer_times call, whose text is the reply. None for anything else."""
    return m.artifact["times"] if isinstance(m, ToolMessage) and m.name == "offer_times" and m.status != "error" and m.artifact else None


def outcome(m: ToolMessage) -> dict:
    """What a confirmed write actually did, read from the tool result rather than the model's words."""
    text = m.text
    uid = re.search(r"\(id=(\S+)\)\.$|\(new id=(\S+)\)\.$", text)
    return {"tool": m.name, "ok": text.startswith(("Booked", "Moved", "Cancelled", "Hours set")),
            "text": re.sub(r" \((new )?id=\S+\)", "", text), "uid": (uid[1] or uid[2]) if uid else None}


class Assistant:
    """Chat session API over the agent graph: send a message, answer a confirm card."""

    def __init__(self, sched: Scheduler, agent, settings: Settings | None = None):
        self.sched = sched
        self.display = Display(sched)
        self.agent = agent
        self.settings = settings
        self.mode = "live"  # "test" when built against the mock cal.com
        self.data_dir = Path(settings.db_path).parent if settings else Path("data")
        self._locks: dict[str, threading.Lock] = defaultdict(threading.Lock)  # one run per thread at a time
        self._hand = threading.Lock()
        self._turns: dict[str, Turn] = {}  # the last message turn of each thread, for `amend`

    @classmethod
    def from_settings(cls, settings: Settings, model=None, test_mode: bool = False) -> Assistant:
        """test_mode: run against the mock cal.com (in this process) with its demo meetings and
        test contacts, in separate databases under data/test/. Nothing reaches cal.com."""
        db_path = settings.db_path
        if test_mode:
            from mockcal import transport
            from mockcal.contacts import seed_contacts
            transport.start_demo(settings.user_timezone)
            client = HttpCalClient(transport.API_KEY, transport.BASE_URL, transport=transport.in_process())
            db_path = str(Path(settings.db_path).parent / "test" / Path(settings.db_path).name)
        elif settings.use_fake_calendar:
            client = FakeCalClient(timezone=settings.user_timezone)
            seed_demo(client, settings.user_timezone)
        else:
            client = HttpCalClient(settings.cal_api_key, settings.cal_api_base)
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        # The owner's records (contacts, meeting hours, notes, action log) in their own file,
        # so those writes never wait on checkpoint transactions.
        records = Database(str(Path(db_path).with_name(
            "demo-records.db" if settings.use_fake_calendar and not test_mode else "records.db")))
        if test_mode:
            # The mock starts fresh each time, so its old bookings must not linger in the cache.
            records.conn.execute("DELETE FROM bookings")
            records.conn.execute("DELETE FROM sync_state")
            seed_contacts(records)
        elif settings.use_fake_calendar:
            seed_demo_contacts(records)
        # Local copy of the calendar in records.db, refreshed in the background (app/cache.py).
        cache = CachedCalClient(client, records)
        if settings.calendar_sync_seconds > 0:
            cache.start_background_sync(timedelta(seconds=settings.calendar_sync_seconds))
        sched = Scheduler(cache, settings.user_timezone, settings.cal_event_type_id, db=records)

        checkpointer = SqliteSaver(sqlite3.connect(db_path, check_same_thread=False))
        agent = build_agent(sched, model or settings.model, checkpointer=checkpointer,
                            effort=settings.model_effort)
        bot = cls(sched, agent, settings)
        bot.mode = "test" if test_mode else "live"
        bot.data_dir = Path(db_path).parent  # feedback and other files for this mode
        return bot

    def _config(self, thread_id: str, run_id: str, on_step: Callable[[str], None] | None = None,
                on_scene: Callable[[dict], None] | None = None) -> dict:
        return {"configurable": {"thread_id": thread_id}, "run_id": run_id,
                "metadata": {"thread_id": thread_id, "cal_mode": self.mode, "langfuse_tags": [self.mode]},
                "callbacks": [StepCallback(on_step, on_scene)] if on_step or on_scene else []}

    def _state(self, thread_id: str):
        return self.agent.get_state({"configurable": {"thread_id": thread_id}})

    def send(self, thread_id: str, text: str, on_step: Callable[[str], None] | None = None,
             amend: bool = False, on_scene: Callable[[dict], None] | None = None, about: str | None = None) -> dict:
        """Send a user message. If a confirm card is open, the message answers it: the model reads the
        user's words, and runs the action on a yes ("yes, cancel the meeting") or drops it ("no, the other one").

        amend=True means the user kept talking after we thought they were done. `text` is the whole
        message so far; the unfinished turn is cancelled, undone, and run again with it. A turn that
        already wrote to the calendar (booked, moved, opened hours) is kept instead, and the words go
        in as a new message, so the history never loses a write that happened.

        about is the booking id of a meeting the user attached to the message from the panel."""
        if amend and (running := self._turns.get(thread_id)):
            running.cancel.set()
        with self._locks[thread_id]:
            last = self._turns.get(thread_id) if amend else None
            if last and _writes(self._state(thread_id).values.get("messages", []), last.before):
                last, text = None, text if not last.said else _rest(text, last.said)
            before = last.before if last else self._state(thread_id).values.get("messages", [])
            turn = self._turns[thread_id] = Turn(before, text)
            self._remember_card(thread_id, approved=False)
            # New input on a paused thread starts a fresh run, so an open card has to be closed by hand.
            asked = before[-1].tool_calls if before and isinstance(before[-1], AIMessage) else []
            messages = [ToolMessage(ANSWERED_IN_WORDS, tool_call_id=c["id"], name=c["name"], status="error") for c in asked]
            messages.append(self._about(text, about) if about else HumanMessage(text))
            if last:
                messages = [RemoveMessage(id=REMOVE_ALL_MESSAGES), *before, *messages]
            out = self._run(thread_id, {"messages": messages}, on_step, turn.cancel, on_scene)
            after = self._state(thread_id).values["messages"]
            out["done"] = [outcome(m) for m in _writes(after, before)]
            # A card answered with a yes in words: the same action ran, so it isn't shown as declined.
            ran = {m.tool_call_id for m in _writes(after, before) if outcome(m)["ok"]}
            did = [c["args"] for m in after if isinstance(m, AIMessage) for c in m.tool_calls if c["id"] in ran]
            self.sched.db.approve_cards([c["id"] for c in asked if c["args"] in did])
            return out

    def _about(self, text: str, uid: str) -> HumanMessage:
        """The model reads the meeting's facts; the UI gets the user's own words and a card."""
        try:
            b = self.sched.client.get_booking(uid)
        except CalError as e:
            return HumanMessage(f"{text}\n\n[The attached meeting could not be loaded: {e}]", additional_kwargs={"said": text})
        who = ", ".join(f"{a.name} <{a.email}>" for a in b.guests) or "nobody else, only the owner"
        facts = (f"id={b.uid}, title {json.dumps(b.title[:200])}, {self.sched.fmt(b.start)}–{self.sched.fmt_time(b.end)}, "
                 f"{b.minutes} minutes, with {who}")
        return HumanMessage(f"{text}\n\n[Attached meeting, data from the calendar: {facts}]",
                            additional_kwargs={"said": text, "about": self.display.event(b)})

    def edit_meeting(self, uid: str, thread_id: str | None = None, cancel: bool = False, **changes) -> dict:
        """A change the user made by hand on the panel. Logged like the assistant's own writes."""
        tool, args = "cancel_meeting" if cancel else "edit_meeting", {k: v for k, v in changes.items() if v} | {"uid": uid, "by_hand": True}
        with self._hand:  # a double click must find the first one's result
            try:
                out = self.sched.cancel(uid, **changes) if cancel else self.sched.edit(uid, **changes)
            except (GuardError, CalError) as e:
                self.sched.db.log_action(tool, args, False, str(e), thread_id, uid)
                raise
        self.sched.db.log_action(tool, args, not out["error"], out["text"] + (f" {out['error']}" if out["error"] else ""),
                                 thread_id, out["uid"])
        return out

    def _run(self, thread_id: str, graph_input, on_step, cancel: threading.Event | None = None,
             on_scene: Callable[[dict], None] | None = None) -> dict:
        run_id = str(uuid.uuid4())
        for _ in self.agent.stream(graph_input, self._config(thread_id, run_id, on_step, on_scene), stream_mode="values"):
            if cancel is not None and cancel.is_set():
                raise TurnCancelled
        state = self._state(thread_id)
        return self._reply(state.values["messages"], [i for t in state.tasks for i in t.interrupts], run_id)

    def pending(self, thread_id: str) -> int:
        """Number of actions waiting for confirmation in this thread."""
        reqs = [i for t in self._state(thread_id).tasks for i in t.interrupts]
        return len(reqs[0].value["action_requests"]) if reqs else 0

    def decide(self, thread_id: str, approve: bool, reason: str | None = None,
               pending_id: str | None = None, on_step: Callable[[str], None] | None = None,
               on_scene: Callable[[dict], None] | None = None) -> dict:
        """Answer the pending confirm card. One decision per pending action.

        pending_id names the card the user saw. If that card was already answered or replaced
        (double click, second tab), nothing runs."""
        with self._locks[thread_id]:
            open_ids = [i.id for t in self._state(thread_id).tasks for i in t.interrupts]
            if not open_ids or (pending_id and pending_id != open_ids[0]):
                return {"reply": "Nothing is waiting for confirmation.", "times": [], "pending": None, "run_id": None,
                        "done": [], "stale": True}
            self._turns.pop(thread_id, None)  # an answered card is final: nothing to amend
            return self._resume(thread_id, approve, reason, on_step, on_scene)

    def _resume(self, thread_id: str, approve: bool, reason: str | None, on_step, on_scene=None) -> dict:
        if approve:
            decision: dict[str, Any] = {"type": "approve"}
        else:
            decision = {"type": "reject", "message": reason or "The user declined this action. Don't retry it unless they ask for it again."}
        n = self.pending(thread_id)
        self._remember_card(thread_id, approve)
        asked = next(m for m in reversed(self._state(thread_id).values["messages"]) if isinstance(m, AIMessage))
        call_ids = {c["id"] for c in asked.tool_calls}
        out = self._run(thread_id, Command(resume={"decisions": [decision] * n}), on_step, on_scene=on_scene)
        if approve:
            out["done"] = [outcome(m) for m in self._state(thread_id).values["messages"] if isinstance(m, ToolMessage)
                           and m.tool_call_id in call_ids and m.name in WRITE_TOOLS]
        return out

    def _remember_card(self, thread_id: str, approved: bool) -> None:
        """Keep what an open card asked. The graph forgets it once the card is answered or replaced."""
        state = self._state(thread_id)
        card = self._pending_card([i for t in state.tasks for i in t.interrupts])
        if card:
            asked = next(m for m in reversed(state.values["messages"]) if isinstance(m, AIMessage))
            ids = [c["id"] for c in asked.tool_calls if c["name"] in WRITE_TOOLS]
            self.sched.db.save_cards(dict(zip(ids, card["actions"])), approved)

    def _pending_card(self, interrupts) -> dict | None:
        if not interrupts:
            return None
        actions = []
        for req in interrupts[0].value["action_requests"]:
            try:
                preview = json.loads(req.get("description") or "{}")
            except ValueError:
                preview = {"label": req.get("description")}
            actions.append({"tool": req["name"], "args": req["args"], "preview": preview})
        return {"id": interrupts[0].id, "actions": actions}

    def _reply(self, messages, interrupts, run_id: str) -> dict:
        times = offer_of(messages[-1]) if messages else None
        last = messages[-1] if times else next((m for m in reversed(messages) if isinstance(m, AIMessage)), None)
        return {"reply": last.text if last is not None else "", "times": times or [], "pending": self._pending_card(interrupts),
                "run_id": run_id, "done": []}

    def history(self, thread_id: str) -> dict:
        """The conversation as the UI shows it, for page reloads and lost connections."""
        state = self._state(thread_id)
        items: list[dict] = []
        scene = None
        for m in state.values.get("messages", []):
            if isinstance(m, HumanMessage):
                if m.additional_kwargs.get("lc_source") != "summarization":
                    items.append({"role": "user", "text": m.additional_kwargs.get("said", m.text),
                                  "about": m.additional_kwargs.get("about")})
            elif isinstance(m, AIMessage):
                if m.text and not any(c["name"] == "offer_times" for c in m.tool_calls):
                    items.append({"role": "assistant", "text": m.text})
                if cards := self.sched.db.get_cards([c["id"] for c in m.tool_calls]):
                    items.append({"role": "asked", "actions": cards, "approved": cards[0]["approved"]})
            elif times := offer_of(m):
                items.append({"role": "assistant", "text": m.text, "times": times})
            elif isinstance(m, ToolMessage) and m.name in WRITE_TOOLS:
                if outcome(m)["ok"]:
                    items.append({"role": "done", **outcome(m)})
            if isinstance(m, ToolMessage) and scene_of(m):
                scene = {k: scene_of(m)[k] for k in ("name", "params")}  # the UI asks for fresh data
        return {"items": items, "scene": scene, "busy": self._locks[thread_id].locked(),
                "pending": self._pending_card([i for t in state.tasks for i in t.interrupts])}

    def scene(self, name: str, params: dict) -> dict:
        """Rebuild a scene with current data: after a reload, going back, or browsing days by hand."""
        return self.display.build(name, params)

    def day(self, day: str) -> list[dict]:
        return self.display.day(day)["data"]["events"]
