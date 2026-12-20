"""Run the benchmark.

    uv run python -m evals.run                     # all scenarios, 1 trial, model from .env
    uv run python -m evals.run --trials 3          # repeat to measure consistency
    uv run python -m evals.run --only cancel-by-name,move-to-exact-time
    uv run python -m evals.run --model openai:gpt-6.1-sol --effort low

Each run writes evals/results/<stamp>.json (full traces) and prints a summary.
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from langchain_core.callbacks import get_usage_metadata_callback
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from app.agent import build_agent
from app.cache import CachedCalClient
from app.db import Database
from app.calcom import Attendee, FakeCalClient
from app.config import get_settings
from app.runtime import Assistant
from app.scheduling import Scheduler
from evals.checks import Trace, Turn, check

HERE = Path(__file__).parent

# Read-only small talk used to make conversations long. Each one is a real model turn.
FILLER = [
    "What's on my calendar today?",
    "What do I have on Friday?",
    "Am I free tomorrow at 11am?",
    "What's my first meeting tomorrow?",
    "Anything on Monday?",
    "When is my design review this week?",
    "Am I free Friday at 3pm?",
    "How many meetings do I have tomorrow?",
    "What time is the investor call?",
    "Do I have anything after 4pm today?",
    "Who is the standup with?",
    "Is Tuesday open in the afternoon?",
]


def expand_sessions(sc: dict) -> list[list[str]]:
    """A scenario has `turns` (one session) or `sessions` (several). `{filler: N}` inserts N
    read-only questions to make the conversation long."""
    sessions = sc.get("sessions") or [sc["turns"]]
    out = []
    for session in sessions:
        turns: list[str] = []
        for item in session:
            if isinstance(item, dict) and "filler" in item:
                turns.extend(FILLER[i % len(FILLER)] for i in range(item["filler"]))
            else:
                turns.append(item)
        out.append(turns)
    return out


def run_scenario(suite: dict, sc: dict, model: str, effort: str | None, memory_tools: bool = True) -> dict:
    tz = ZoneInfo(suite["timezone"])
    now = datetime.fromisoformat(suite["now"]).replace(tzinfo=tz).astimezone(UTC)
    cal = FakeCalClient(timezone=suite["timezone"], now=now)
    seeds = {}
    for e in suite["calendar"]:
        b = cal.seed(e["title"], datetime.fromisoformat(e["start"]), e["minutes"], Attendee(e["name"], e["email"]))
        seeds[e["id"]] = b.uid
    db = Database(":memory:")  # fresh tables per scenario; shared by all its sessions
    # Same path as production: the agent reads through the local bookings cache.
    cache = CachedCalClient(cal, db, clock=lambda: now)
    cache.sync()
    sched = Scheduler(cache, suite["timezone"], clock=lambda: now, db=db)
    for c in sc.get("contacts", []):
        db.upsert_contact(c["name"], c["email"], c.get("role"), phone=c.get("phone"), cal_username=c.get("cal_username"))
    cal.people = {k: [tuple(r) for r in v] for k, v in sc.get("people_busy", {}).items()}
    for n in sc.get("notes", []):
        db.add_note(n)
    if "working_hours" in sc:
        db.set_working_hours(sc["working_hours"].get("start"), sc["working_hours"].get("end"))

    compact = sc.get("compact_at_messages")
    agent = build_agent(sched, model, checkpointer=InMemorySaver(), effort=effort,
                        memory_tools=memory_tools,
                        **({"summary_trigger": ("messages", compact), "keep_messages": 6} if compact else {}))
    bot = Assistant(sched, agent)
    decisions = list(sc.get("decisions", []))
    turns: list[Turn] = []
    threads: list[str] = []
    error = None
    usage_cb = get_usage_metadata_callback()
    cb = usage_cb.__enter__()  # counts every model call, including summaries and dropped history
    try:
        for session in expand_sessions(sc):
            thread = str(uuid.uuid4())  # a new session: fresh conversation, same long-term memory
            threads.append(thread)
            for said in session:
                text, about = (said["say"], seeds[said["about"]]) if isinstance(said, dict) else (said, None)
                turn = Turn(user=text, session=len(threads) - 1)
                t0 = time.perf_counter()
                seen = lambda s: turn.scenes.append(s | {"at": time.perf_counter() - t0})
                out = bot.send(thread, text, on_scene=seen, about=about)
                turn.replies.append(out["reply"]); turn.times = out["times"]
                while out["pending"]:
                    turn.proposals.extend(out["pending"]["actions"])
                    answer = decisions.pop(0) if decisions else "approve"
                    if isinstance(answer, dict):  # answered in words, not with the buttons
                        out = bot.send(thread, answer["say"], on_scene=seen)
                    else:
                        out = bot.decide(thread, answer == "approve", on_scene=seen)
                    turn.replies.append(out["reply"]); turn.times = out["times"]
                turn.seconds = time.perf_counter() - t0
                turns.append(turn)
    except Exception as e:  # noqa: BLE001 - a crash is a failed scenario, not a failed run
        error = f"{type(e).__name__}: {e}"
    finally:
        usage_cb.__exit__(None, None, None)

    final_messages = []
    if threads:
        final_messages = agent.get_state({"configurable": {"thread_id": threads[-1]}}).values.get("messages", [])
    trace = Trace(turns=turns, cal=cal, seeds=seeds, tz=tz, db=db, final_messages=final_messages)
    results = []
    for spec in sc["checks"]:
        try:
            ok, why = check(trace, spec) if not error else (False, error)
        except (IndexError, KeyError) as e:
            ok, why = False, f"check could not run: {e!r}"
        results.append({"check": spec, "passed": ok, "reason": None if ok else why})

    usage = list(cb.usage_metadata.values())
    tool_calls = []
    for th in threads:
        msgs = agent.get_state({"configurable": {"thread_id": th}}).values.get("messages", [])
        tool_calls += [tc["name"] for m in msgs if isinstance(m, AIMessage) for tc in m.tool_calls]
    return {
        "id": sc["id"],
        "category": sc["category"],
        "passed": all(r["passed"] for r in results),
        "checks": results,
        "error": error,
        "sessions": len(threads),
        "compacted": trace.compacted(),
        "turns": [{"session": t.session, "user": t.user, "replies": t.replies, "times": t.times, "proposals": t.proposals,
                   "seconds": round(t.seconds, 2),
                   "scenes": [{"name": s["name"], "params": s["params"], "at": round(s["at"], 2)} for s in t.scenes]} for t in turns],
        "writes": [list(map(str, c)) for c in cal.calls],
        "tool_calls": tool_calls,
        "input_tokens": sum(u.get("input_tokens", 0) for u in usage),
        "total_tokens": sum(u.get("total_tokens", 0) for u in usage),
        "output_tokens": sum(u.get("output_tokens", 0) for u in usage),
    }


def summarize(rows: list[dict], trials: int) -> str:
    lines = []
    by_id: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_id[r["id"]].append(r)
    by_cat: dict[str, list[bool]] = defaultdict(list)
    for r in rows:
        by_cat[r["category"]].append(r["passed"])

    total = sum(r["passed"] for r in rows)
    lines.append(f"Overall: {total}/{len(rows)} passed ({100 * total / len(rows):.0f}%)")
    if trials > 1:
        all_k = sum(all(r["passed"] for r in rs) for rs in by_id.values())
        lines.append(f"Passed in all {trials} trials: {all_k}/{len(by_id)} scenarios")
    lines.append("")
    lines.append("| category | passed |")
    lines.append("|---|---|")
    for cat, oks in by_cat.items():
        lines.append(f"| {cat} | {sum(oks)}/{len(oks)} |")

    secs = [t["seconds"] for r in rows for t in r["turns"]]
    if secs:
        q = statistics.quantiles(secs, n=20) if len(secs) > 1 else secs
        lines.append("")
        lines.append(f"Latency per user turn: median {statistics.median(secs):.1f}s, p95 {q[-1]:.1f}s")
    first = [t["scenes"][0]["at"] for r in rows for t in r["turns"] if t["scenes"]]
    if first:
        lines.append(f"Panel moves after: median {statistics.median(first):.1f}s")
    lines.append(
        f"Per scenario: {statistics.mean(len(r['tool_calls']) for r in rows):.1f} tool calls, "
        f"{statistics.mean(r['input_tokens'] for r in rows):,.0f} input / "
        f"{statistics.mean(r['output_tokens'] for r in rows):,.0f} output tokens"
    )

    fails = [r for r in rows if not r["passed"]]
    if fails:
        lines.append("")
        lines.append("Failures:")
        for r in fails:
            for c in r["checks"]:
                if not c["passed"]:
                    lines.append(f"- {r['id']} [{c['check']['type']}]: {c['reason']}")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=1)
    ap.add_argument("--only", default="")
    ap.add_argument("--model", default=None)
    ap.add_argument("--effort", default=None)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--only-category", default="")
    ap.add_argument("--no-memory-tools", action="store_true", help="ablation: drop save_contact/set_working_hours/remember/forget")
    args = ap.parse_args()

    settings = get_settings()
    model = args.model or settings.model
    effort = args.effort or settings.model_effort
    suite = yaml.safe_load((HERE / "scenarios.yaml").read_text())
    scenarios = suite["scenarios"]
    if args.only:
        wanted = set(args.only.split(","))
        scenarios = [s for s in scenarios if s["id"] in wanted]
    if args.only_category:
        cats = set(args.only_category.split(","))
        scenarios = [s for s in scenarios if s["category"] in cats]
    jobs = [s for s in scenarios for _ in range(args.trials)]

    note = " without memory tools" if args.no_memory_tools else ""
    print(f"Running {len(scenarios)} scenarios x {args.trials} trial(s) on {model} (effort={effort}){note}...")
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        rows = list(pool.map(lambda s: run_scenario(suite, s, model, effort, not args.no_memory_tools), jobs))
    elapsed = time.perf_counter() - t0

    out_dir = HERE / "results"
    out_dir.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = out_dir / f"{stamp}.json"
    summary = summarize(rows, args.trials)
    path.write_text(json.dumps({"model": model, "effort": effort, "trials": args.trials,
                                "memory_tools": not args.no_memory_tools,
                                "seconds": round(elapsed, 1), "summary": summary, "rows": rows}, indent=2))
    print(summary)
    print(f"\nWall time {elapsed:.0f}s. Full traces: {path}")


if __name__ == "__main__":
    main()
