"""Terminal chat: `uv run python -m app.cli`."""

from __future__ import annotations

import uuid

from dotenv import load_dotenv

from app.config import get_settings
from app.runtime import Assistant


def show(out: dict) -> dict | None:
    if out["reply"]:
        print(f"\nassistant> {out['reply']}")
    pending = out["pending"]
    if pending:
        for a in pending["actions"]:
            p = a["preview"]
            print(f"\n  [confirm {p.get('kind', a['tool'])}] {p.get('title', '')} | {p.get('label', '')}")
            if p.get("notice"):
                print(f"  {p['notice']}")
    return pending


def main() -> None:
    load_dotenv()
    settings = get_settings()
    bot = Assistant.from_settings(settings)
    thread = str(uuid.uuid4())
    where = "demo calendar (no CAL_API_KEY set)" if settings.use_fake_calendar else "cal.com"
    print(f"Scheduling assistant on {where}, time zone {settings.user_timezone}. Ctrl-C to quit.")
    while True:
        try:
            text = input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not text:
            continue
        pending = show(bot.send(thread, text))
        while pending:
            answer = input("  confirm? [y/N] ").strip().lower()
            pending = show(bot.decide(thread, answer in ("y", "yes")))


if __name__ == "__main__":
    main()
