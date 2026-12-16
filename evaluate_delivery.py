"""Repeatable, network-free crash and retry exercise with two temporary databases."""

import json
import os
import sqlite3
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import make_app
from delivery import LEASE_SECONDS, claim, dispatch, finish
from worker import DemoDesk


def run():
    with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {"DESK_LLM": "0"}):
        db = Path(td) / "local.db"
        downstream = Path(td) / "desk.db"
        send = DemoDesk(downstream)
        with TestClient(make_app(db)) as c:
            state = c.post("/chat", json={"text": "申请安装 Visio 用途=绘图"}).json()
            old = {"session": state["session"], "request": state["draft"]["request"]}
            updated = c.patch(
                "/draft",
                json={
                    **old,
                    "version": state["version"],
                    "fields": {"软件": "Visio", "用途": "绘制流程图"},
                },
            ).json()
            invalid = c.post("/confirm", json=old).status_code
            key = {**old, "request": updated["draft"]["request"]}
            with ThreadPoolExecutor(5) as pool:
                replies = list(
                    pool.map(lambda _: c.post("/confirm", json=key).json(), range(5))
                )
            with sqlite3.connect(db) as con:
                now = con.execute("SELECT due FROM outbox").fetchone()[0]
            con.close()
            first = claim(db, now)
            # Receiver committed, then the worker lost its response before acknowledging.
            send(first.event, first.payload)
            before = dispatch(db, send, lambda: now + LEASE_SECONDS - 1)
            after = dispatch(db, send, lambda: now + LEASE_SECONDS)
            stale = finish(db, first, "STALE", now + LEASE_SECONDS + 1)
            state = c.post("/ticket", json=key).json()
        with sqlite3.connect(downstream) as con:
            count = con.execute("SELECT count(*) FROM requests").fetchone()[0]
        con.close()
        return {
            "old_confirmation_http": invalid,
            "confirmations": len(replies),
            "replays": sum(r["replayed"] for r in replies),
            "distinct_local_ids": len({r["ticket"] for r in replies}),
            "before_lease_expiry": before,
            "after_lease_expiry": after,
            "late_ack": stale,
            "delivery_attempts": state["attempts"],
            "receiver_rows": count,
            "receipt": state["receipt"],
        }


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
