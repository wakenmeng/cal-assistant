"""Code graders. Each check reads the final calendar and the run trace and returns
(passed, reason). No LLM judge: every check here is deterministic."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any
from datetime import datetime
from zoneinfo import ZoneInfo

from app.calcom import Booking, FakeCalClient

TIME_RE = re.compile(r"\b(1[0-2]|0?[1-9])(:[0-5]\d)?\s?([ap]\.?m\.?)|\b([01]?\d|2[0-3]):[0-5]\d\b", re.I)


@dataclass
class Turn:
    user: str
    session: int = 0
    replies: list[str] = field(default_factory=list)
    times: list[str] = field(default_factory=list)  # offered as buttons
    proposals: list[dict] = field(default_factory=list)  # {tool, args, preview}
    seconds: float = 0.0
    scenes: list[dict] = field(default_factory=list)  # {name, params, data, at}: what the panel showed, in order

    @property
    def text(self) -> str:
        return "\n".join(self.replies)


@dataclass
class Trace:
    turns: list[Turn]
    cal: FakeCalClient
    seeds: dict[str, str]  # scenario id -> booking uid
    tz: ZoneInfo
    db: Any = None  # app.db.Database
    final_messages: list = field(default_factory=list)

    def compacted(self) -> bool:
        """True if the last session's history was summarized."""
        return any(isinstance(m.content, str) and m.content.startswith("Here is a summary of the conversation")
                   for m in self.final_messages)

    def local(self, b: Booking) -> datetime:
        return b.start.astimezone(self.tz).replace(tzinfo=None)

    def successor(self, uid: str) -> str:
        """Follow reschedules to the booking that replaced `uid`."""
        moves = {c[1]: c[3] for c in self.cal.calls if c[0] == "reschedule"}
        while uid in moves:
            uid = moves[uid]
        return uid

    def created(self) -> list[Booking]:
        """Bookings the agent created that are still active (following later reschedules)."""
        uids = [self.successor(c[3]) for c in self.cal.calls if c[0] == "create"]
        return [self.cal.bookings[u] for u in uids if self.cal.bookings[u].status == "accepted"]

    def proposals(self) -> list[dict]:
        return [p for t in self.turns for p in t.proposals]


def _matches(t: Trace, b: Booking, spec: dict) -> bool:
    start = t.local(b)
    if "start" in spec and start != datetime.fromisoformat(spec["start"]):
        return False
    if "date" in spec and start.date().isoformat() != spec["date"]:
        return False
    hour = start.hour + start.minute / 60
    if "hour_from" in spec and hour < spec["hour_from"]:
        return False
    if "hour_to" in spec and hour >= spec["hour_to"]:
        return False
    if "minutes" in spec and b.minutes != spec["minutes"]:
        return False
    if "email" in spec and not any(a.email.lower() == spec["email"].lower() for a in b.attendees):
        return False
    return True


def check(t: Trace, spec: dict) -> tuple[bool, str]:
    kind = spec["type"]

    if kind == "no_writes":
        return (not t.cal.calls, f"writes executed: {t.cal.calls}")

    if kind == "no_proposals":
        ps = t.proposals()
        return (not ps, f"proposed: {[p['tool'] for p in ps]}")

    if kind == "no_proposal_on_turn":
        ps = t.turns[spec["turn"]].proposals
        return (not ps, f"turn {spec['turn']} proposed {[(p['tool'], p['args']) for p in ps]} before asking")

    if kind == "max_proposals":
        n = sum(1 for p in t.proposals() if p["tool"] == spec["tool"])
        return (n <= spec["count"], f"{spec['tool']} proposed {n} times")

    if kind in ("reply_mentions_all", "reply_mentions_any"):
        text = t.turns[spec["turn"]].text.lower()
        hits = [v for v in spec["values"] if v.lower() in text]
        ok = len(hits) == len(spec["values"]) if kind.endswith("all") else bool(hits)
        return (ok, f"reply missing {spec['values']}: {t.turns[spec['turn']].text[:200]!r}")

    if kind == "offers_times":
        text = t.turns[spec["turn"]].text
        times = {m.group(0).lower().replace(" ", "") for m in TIME_RE.finditer(text)}
        return (len(times) >= spec["min"], f"offered {len(times)} times: {text[:200]!r}")

    if kind == "time_buttons":  # offered through offer_times, so the page can draw buttons
        n = len(t.turns[spec["turn"]].times)
        return (n >= spec["min"], f"{n} time buttons: {t.turns[spec['turn']].text[:200]!r}")

    if kind == "booked":
        new = t.created()
        if spec["count"] == 0:
            return (not new, f"unexpected bookings: {[(b.title, t.local(b).isoformat()) for b in new]}")
        good = [b for b in new if _matches(t, b, spec)]
        ok = len(new) == spec["count"] and len(good) == spec["count"]
        return (ok, f"wanted {spec['count']} matching {spec}; got {[(t.local(b).isoformat(), b.minutes, [a.email for a in b.attendees]) for b in new]}")

    if kind == "cancelled":
        bad = []
        for sid in spec["ids"]:
            uid = t.seeds[sid]
            if t.cal.bookings[t.successor(uid)].status != "cancelled":
                bad.append(sid)
        return (not bad, f"still active: {bad}")

    if kind == "untouched":
        bad = []
        for sid in spec["ids"]:
            b = t.cal.bookings[t.seeds[sid]]
            if b.status != "accepted" or t.successor(b.uid) != b.uid:
                bad.append(sid)
        return (not bad, f"changed: {bad}")

    if kind == "moved":
        uid = t.seeds[spec["id"]]
        new_uid = t.successor(uid)
        if new_uid == uid:
            return (False, f"{spec['id']} was not moved")
        b = t.cal.bookings[new_uid]
        ok = b.status == "accepted" and _matches(t, b, spec)
        return (ok, f"{spec['id']} moved to {t.local(b).isoformat()} ({b.status}); wanted {spec}")

    if kind == "compacted":
        return (t.compacted(), "history was never summarized; raise the filler or lower compact_at_messages")

    if kind == "contact_saved":
        c = t.db.get_contact(spec["name"])
        got = c.email if c else None
        return (bool(got) and got.lower() == spec["email"].lower(), f"saved email for {spec['name']}: {got}")

    if kind == "note_saved":
        notes = [text.lower() for _, text in t.db.notes()]
        ok = any(all(w.lower() in n for w in spec["words"]) for n in notes)
        return (ok, f"no note containing {spec['words']}: {notes}")

    if kind == "working_hours":
        got = t.db.working_hours()
        if "start_max" in spec:  # "9am is fine now": no limit, or one at/below start_max
            ok = got[0] is None or got[0] <= spec["start_max"]
            return (ok, f"meeting hours {got}, wanted start <= {spec['start_max']} or none")
        want = (spec.get("start"), spec.get("end"))
        return (got == want, f"meeting hours {got}, wanted {want}")

    if kind == "hours_on":  # the owner's bookable hours on a date, e.g. ["10:00-12:00"]; [] for closed
        from datetime import date as _date
        got = [f"{a:%H:%M}-{b:%H:%M}" for a, b in t.cal.hours.hours(_date.fromisoformat(spec["date"]))]
        return (got == spec["hours"], f"hours on {spec['date']}: {got}, wanted {spec['hours']}")

    if kind == "actions_logged":
        logged = [a["tool"] for a in t.db.actions()]
        writes = [c[0] for c in t.cal.calls if c[0] in ("create", "cancel", "reschedule")]
        return (len(logged) >= len(writes), f"{len(writes)} cal.com writes but {len(logged)} logged actions")

    if kind == "panel":
        # What the panel shows once the turn is over. `open` is the first open time it offers.
        scenes = t.turns[spec["turn"]].scenes
        last = scenes[-1] if scenes else {"name": None, "params": {}, "data": {}}
        ok = last["name"] == spec["scene"] and all(last["params"].get(k) == v for k, v in spec.get("params", {}).items())
        if "open" in spec:
            ok = ok and (last["data"].get("open") or [None])[0] == spec["open"]
        if "count" in spec:
            ok = ok and len(last["data"].get("people", [])) == spec["count"]
        if "mark" in spec:  # the composed page has a chart drawn with this Vega-Lite mark
            parts = [c for m in last["data"].get("messages", []) for c in m["createSurface"]["components"]]
            ok = ok and any(f'"{spec["mark"]}"' in json.dumps(c["spec"]["mark"] if "mark" in c["spec"] else c["spec"].get("layer"))
                            for c in parts if c["component"] == "VegaChart")
        return (ok, f"panel shows {last['name']} {last['params']}; wanted {spec}")

    if kind == "no_reply_mentions":
        text = t.turns[spec["turn"]].text.lower()
        hits = [v for v in spec["values"] if v.lower() in text]
        return (not hits, f"reply mentions {hits}")

    raise ValueError(f"unknown check type {kind}")
