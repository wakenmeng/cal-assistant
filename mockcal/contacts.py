"""Put the test contacts from mockcal/demo.json into the app's contacts table.

    uv run python -m mockcal.contacts data/on-mock/records.db

Safe to run again: contacts are updated by name. Use it only on a database for local testing.
"""

import argparse
import json
from pathlib import Path

from app.db import Database
from mockcal.server import DEMO_FILE


def seed_contacts(db: Database, path: Path = DEMO_FILE) -> int:
    contacts = json.loads(path.read_text())["contacts"]
    for c in contacts:
        db.upsert_contact(c["name"], c["email"], c.get("role"), source="user",
                          phone=c.get("phone"), cal_username=c.get("cal_username"))
    return len(contacts)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("db", help="path to the app's records.db (created if missing)")
    args = ap.parse_args()
    Path(args.db).parent.mkdir(parents=True, exist_ok=True)
    print(f"Saved {seed_contacts(Database(args.db))} test contacts to {args.db}")
