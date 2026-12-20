"""uv run python -m mockcal [--port 8099] [--now 2030-06-19T15:00:00Z] [--seed demo|none]"""

import argparse
import os

import uvicorn

ap = argparse.ArgumentParser(description="Mock cal.com API v2")
ap.add_argument("--host", default="127.0.0.1")
ap.add_argument("--port", type=int, default=8099)
ap.add_argument("--now", help="freeze the clock at this UTC time")
ap.add_argument("--timezone", help="owner time zone (default America/Los_Angeles)")
ap.add_argument("--seed", choices=["demo", "none"], default="demo",
                help="demo (default): start with the test meetings and public calendars in mockcal/demo.json")
args = ap.parse_args()
if args.now:
    os.environ["MOCK_NOW"] = args.now
if args.timezone:
    os.environ["MOCK_TIMEZONE"] = args.timezone

from mockcal.server import app, load_demo, state  # noqa: E402

state.reset()
if args.seed == "demo":
    print(f"Loaded {load_demo()} test meetings from mockcal/demo.json")
print(f"Mock cal.com on http://{args.host}:{args.port}/v2  (API key: {sorted(state.keys)[0]})")
uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
