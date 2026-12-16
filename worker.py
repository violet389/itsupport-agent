"""Deliver to a separate local demonstration database. Never contacts a remote service."""

import argparse
import json
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from delivery import dispatch, requeue


class DemoDesk:
    def __init__(self, path):
        self.path = path

    def __call__(self, event, payload):
        try:
            with closing(sqlite3.connect(self.path, timeout=5)) as c, c:
                c.execute("""CREATE TABLE IF NOT EXISTS requests(
                    id INTEGER PRIMARY KEY,event TEXT UNIQUE NOT NULL,body TEXT NOT NULL)""")
                c.execute(
                    "INSERT INTO requests(event,body) VALUES(?,?) ON CONFLICT(event) DO NOTHING",
                    (event, json.dumps(payload, ensure_ascii=False)),
                )
                row = c.execute(
                    "SELECT id FROM requests WHERE event=?", (event,)
                ).fetchone()
                return f"DEMO-{row[0]:06d}"
        except sqlite3.OperationalError as exc:
            raise OSError("Local desk unavailable") from exc


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path, default=Path(os.getenv("DESK_DB", "desk.db")))
    group = p.add_mutually_exclusive_group()
    group.add_argument("--once", action="store_true")
    group.add_argument("--requeue", type=int, metavar="TICKET")
    args = p.parse_args()
    if not args.db.is_file():
        p.error("Start the API before running the worker")
    if args.requeue is not None:
        print("queued" if requeue(args.db, args.requeue) else "unchanged")
        return
    receiver = DemoDesk(args.db.with_suffix(".receiver.db"))
    while True:
        outcome = dispatch(args.db, receiver)
        if outcome != "idle" or args.once:
            print(outcome, flush=True)
        if args.once:
            return
        if outcome == "idle":
            time.sleep(1)


if __name__ == "__main__":
    main()
