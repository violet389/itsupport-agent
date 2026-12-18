"""Local concurrency, cross-user denial, delivery replay and public API smoke test."""

import argparse
import hashlib
import json
import os
import secrets
import sqlite3
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from delivery import dispatch
from worker import Gateway


def run(root, public, threads=8, count=64, local=False):
    auth = root / "accounts.json"
    tokens = [secrets.token_urlsafe(32) for _ in range(count + 1)]
    auth.write_text(
        json.dumps(
            {
                hashlib.sha256(t.encode()).hexdigest(): {
                    "subject": f"example/{i}",
                    "role": "operator" if i == count else "user",
                }
                for i, t in enumerate(tokens)
            }
        )
    )
    db = root / "ops.db"
    os.environ.update(
        DESK_ACCESS_FILE=str(auth),
        DESK_LLM="0",
        DESK_LANGFUSE="0",
        DESK_LOCAL_AGENT="0",
        DESK_DB=str(db),
    )
    for k in [
        "DESK_TICKETS_DIR",
        "DESK_PUBLIC_DIR",
        "DESK_INCIDENTS_FILE",
        "DESK_BGE_DIR",
        "DESK_RERANK_DIR",
    ]:
        os.environ.pop(k, None)
    if public:
        os.environ["DESK_PUBLIC_DIR"] = str(public)
        os.environ["DESK_TICKETS_DIR"] = str(public / "tickets")
    from app import app

    def headers(i):
        return {"Authorization": "Bearer " + tokens[i]}

    with TestClient(app) as c:

        def draft(i):
            res = (
                c.post(
                    "/chat",
                    headers=headers(i),
                    json={"text": f"申请 Visio 用途=制图{i}"},
                )
                .raise_for_status()
                .json()
            )
            return {"session": res["session"], "request": res["draft"]["request"]}

        def confirm(i):
            start = time.perf_counter()
            answer = (
                c.post("/confirm", headers=headers(i), json=keys[i])
                .raise_for_status()
                .json()
            )
            return (
                answer["ticket"],
                answer["replayed"],
                round((time.perf_counter() - start) * 1000),
            )

        def cross(i):
            return c.post(
                "/confirm", headers=headers((i + 1) % count), json=keys[i]
            ).status_code

        with ThreadPoolExecutor(threads) as pool:
            keys = list(pool.map(draft, range(count)))
            denied = list(pool.map(cross, range(count)))
            confirmations = list(
                pool.map(confirm, [i for i in range(count) for _ in range(4)])
            )
        assert set(denied) == {404}
        assert len({r[0] for r in confirmations}) == count
        assert sum(not r[1] for r in confirmations) == count
        for i in range(count):
            assert len({r[0] for r in confirmations[i * 4 : i * 4 + 4]}) == 1
        evidence = []
        live = []
        if public:
            from public_cases import split

            sample = next(r[2] for r in split(public)[3] if "?" not in r[2].values())
            data = {
                "text": "Ubuntu wifi adapter not working after upgrade",
                "context": sample,
            }
            assert c.post("/assist", headers=headers(0), json=data).status_code == 403
            result = (
                c.post("/assist", headers=headers(count), json=data)
                .raise_for_status()
                .json()
            )
            evidence = result["observations"]
            assert (
                set(result["evidence"]) == {"risk", "similar", "queue"}
                and result["evidence"]["similar"]
            )
            assert result["advisory_only"]
            if local:
                os.environ["DESK_LOCAL_AGENT"] = "1"
                for text in (
                    "Ubuntu wifi adapter not working after upgrade",
                    "Ubuntu 外接显示器休眠后黑屏",
                ):
                    res = (
                        c.post(
                            "/assist",
                            headers=headers(count),
                            json={**data, "text": text},
                        )
                        .raise_for_status()
                        .json()
                    )
                    assert (
                        res["tokens"]
                        and res["advisory_only"]
                        and "risk" in res["evidence"]
                    )
                    live.append(
                        {"actions": res["observations"], "tokens": res["tokens"]}
                    )
    sent = {}

    def ack(req):
        event = req.headers["idempotency-key"]
        assert set(json.loads(req.content)) == {
            "type",
            "issue",
            "fields",
            "guides",
            "feedback",
        }
        if event not in sent:
            sent[event] = len(sent) + 1
            raise httpx.ReadTimeout("lost ACK")
        return httpx.Response(
            200, json={"event": event, "receipt": f"REF-{sent[event]}"}
        )

    receiver = Gateway(
        "https://example.invalid/adapter",
        "local-test-only",
        transport=httpx.MockTransport(ack),
    )
    now = int(time.time()) + 1
    for moment, outcome in [(now, "retry"), (now + 10, "delivered")]:
        for _ in range(count):
            assert dispatch(db, receiver, clock=lambda t=moment: t) == outcome
    with closing(sqlite3.connect(db)) as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM outbox WHERE status='delivered' AND attempts=2"
        ).fetchone()[0]
        assert n == count == len(sent)
    return {
        "mode": "in-process TestClient, SQLite, simulated gateway, no LLM on writes",
        "threads": threads,
        "drafts": count,
        "cross_owner_denied": len(denied),
        "confirm_requests": len(confirmations),
        "tickets": n,
        "confirm_p95_ms": sorted(r[2] for r in confirmations)[
            int(0.95 * len(confirmations))
        ],
        "simulated_requests": 2 * count,
        "receiver_records": len(sent),
        "assist_tools": evidence,
        "local_assist": live,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--public", type=Path)
    p.add_argument("--local", action="store_true")
    args = p.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        if args.local and not args.public:
            p.error("--local requires --public")
        result = run(Path(tmp), args.public, local=args.local)
    print(result)
    Path("operations-results.json").write_text(json.dumps(result, indent=2) + "\n")
