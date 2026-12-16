"""Transactional outbox for confirmed tickets. No network I/O under a write lock."""

import json
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from typing import Protocol

SCHEMA = """
CREATE TABLE IF NOT EXISTS outbox (
 ticket INTEGER PRIMARY KEY REFERENCES tickets(id),
 event TEXT UNIQUE NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('queued','sending','retry','delivered','dead')),
 attempts INTEGER NOT NULL DEFAULT 0,
 due INTEGER NOT NULL,
 lease TEXT,
 receipt TEXT
);
CREATE INDEX IF NOT EXISTS outbox_ready ON outbox (status,due,ticket);
"""
MAX_ATTEMPTS = 5
LEASE_SECONDS = 30


@dataclass(frozen=True)
class Job:
    ticket: int
    event: str
    lease: str
    attempts: int
    payload: dict


class Receiver(Protocol):
    def __call__(self, event: str, payload: dict) -> str:
        """Use event as the idempotency key. Return a stable reference or raise OSError."""
        ...


@contextmanager
def transaction(db):
    with closing(sqlite3.connect(db, timeout=10)) as c, c:
        c.execute("BEGIN IMMEDIATE")
        yield c


def enqueue(c, ticket):
    # Called in the same transaction as the ticket and the session update.
    c.execute(
        "INSERT INTO outbox(ticket,event,status,due) VALUES (?,?,'queued',?)",
        (ticket, secrets.token_hex(16), int(time.time())),
    )


def status(c, session, request):
    row = c.execute(
        """SELECT t.id,o.status,o.attempts,o.receipt
       FROM tickets t LEFT JOIN outbox o ON o.ticket=t.id
       WHERE t.session=? AND t.request=?""",
        (session, request),
    ).fetchone()
    if row:
        return {
            "ticket": row[0],
            "status": row[1] or "local_only",
            "attempts": row[2] or 0,
            "receipt": row[3],
        }


def claim(db, now):
    with transaction(db) as c:
        # A process might have crashed during its final delivery.
        c.execute(
            """UPDATE outbox SET status='dead',lease=NULL
            WHERE status='sending' AND due<=? AND attempts>=?""",
            (now, MAX_ATTEMPTS),
        )
        row = c.execute(
            """SELECT ticket,event,attempts,payload FROM outbox
            JOIN tickets ON id=ticket WHERE status IN ('queued','retry','sending')
            AND due<=? AND attempts<? ORDER BY due,ticket LIMIT 1""",
            (now, MAX_ATTEMPTS),
        ).fetchone()
        if not row:
            return None
        ticket, event, attempts, raw = row
        lease = secrets.token_hex(16)
        c.execute(
            """UPDATE outbox SET status='sending',attempts=attempts+1,lease=?,due=?
                 WHERE ticket=?""",
            (lease, now + LEASE_SECONDS, ticket),
        )
        # Allowlist the business fields. Session and confirmation keys stay local.
        ticket_data = json.loads(raw)
        return Job(
            ticket,
            event,
            lease,
            attempts + 1,
            {
                k: ticket_data[k]
                for k in ("type", "issue", "fields", "guides", "feedback")
            },
        )


def finish(db, job, receipt, now):
    outcome = (
        "delivered"
        if receipt
        else ("dead" if job.attempts >= MAX_ATTEMPTS else "retry")
    )
    with transaction(db) as c:
        changed = c.execute(
            """UPDATE outbox SET status=?,receipt=?,due=?,lease=NULL
              WHERE ticket=? AND status='sending' AND lease=?""",
            (outcome, receipt, now + 2**job.attempts, job.ticket, job.lease),
        ).rowcount
        return outcome if changed else "superseded"


def dispatch(db, send: Receiver, clock=time.time):
    job = claim(db, int(clock()))
    if not job:
        return "idle"
    try:
        ref = send(job.event, job.payload)
        if not isinstance(ref, str) or not ref.strip() or len(ref) > 80:
            ref = None
    except OSError:
        ref = None
    return finish(db, job, ref, int(clock()))


def requeue(db, ticket):
    """Operator-only recovery. Keep the event key even after an ambiguous timeout."""
    with transaction(db) as c:
        return bool(
            c.execute(
                """UPDATE outbox SET status='queued',due=0,attempts=0
                       WHERE ticket=? AND status='dead'""",
                (ticket,),
            ).rowcount
        )
