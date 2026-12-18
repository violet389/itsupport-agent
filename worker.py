"""Local delivery by default. Explicit --gateway enables an HTTPS ITSM adapter."""

import argparse
import json
import os
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import httpx

from delivery import dispatch, requeue


class Gateway:
    def __init__(self, url, token, *, transport=None):
        parsed = httpx.URL(url)
        if (
            parsed.scheme != "https"
            or not parsed.host
            or parsed.userinfo
            or parsed.query
            or parsed.fragment
            or not token.strip()
        ):
            raise ValueError("Expected an explicit HTTPS endpoint and token")
        self.url, self.token, self.transport = parsed, token, transport

    def __call__(self, event, payload):
        try:
            with httpx.Client(
                transport=self.transport,
                timeout=5,
                trust_env=False,
                follow_redirects=False,
            ) as client:
                response = client.post(
                    self.url,
                    headers={
                        "Authorization": "Bearer " + self.token,
                        "Idempotency-Key": event,
                    },
                    json=payload,
                )
                if response.status_code not in (200, 201):
                    raise OSError("Unacknowledged")
                ack = response.json()
                if ack["event"] != event or not re.fullmatch(
                    r"[a-zA-Z0-9_-]{1,80}", ack["receipt"]
                ):
                    raise ValueError("Receipt mismatch")
                return ack["receipt"]
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            raise OSError("No verified receipt") from None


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
    p.add_argument(
        "--gateway",
        action="store_true",
        help="Send confirmed tickets to the configured HTTPS gateway",
    )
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
    receiver = (
        Gateway(os.environ["DESK_ITSM_URL"], os.environ["DESK_ITSM_TOKEN"])
        if args.gateway
        else DemoDesk(args.db.with_suffix(".receiver.db"))
    )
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
