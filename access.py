"""Opt-in, deny-by-default bearer identities. No key material goes in the database."""

import hashlib
import json
import os
import re
from contextvars import ContextVar
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import JSONResponse

principal = ContextVar("principal", default="")
SCHEMA = "CREATE TABLE IF NOT EXISTS session_owners(session TEXT PRIMARY KEY,owner TEXT NOT NULL);"
USER = {"/chat", "/team", "/confirm", "/draft", "/ticket", "/memory", "/feedback"}
STAFF = {"/assist", "/triage"}


def install(app):
    name = os.getenv("DESK_ACCESS_FILE")
    if name is None:
        return
    records = json.loads(Path(name).read_text(encoding="utf8"))
    if not isinstance(records, dict) or not records:
        raise ValueError("Missing identities")
    for key, identity in records.items():
        if (
            not re.fullmatch("[0-9a-f]{64}", key)
            or not isinstance(identity, dict)
            or not re.fullmatch(
                r"[a-zA-Z0-9_-]{1,50}/[a-zA-Z0-9_-]{1,64}", identity.get("subject", "")
            )
            or identity.get("role") not in ("user", "operator", "auditor")
        ):
            raise ValueError("Invalid access record")

    @app.middleware("http")
    async def gate(request, call_next):
        path = request.url.path
        if path in ("/", "/health"):
            return await call_next(request)
        auth = request.headers.get("authorization", "")
        token = auth[7:] if auth.startswith("Bearer ") else ""
        row = (
            records.get(hashlib.sha256(token.encode()).hexdigest())
            if len(token) >= 32
            else None
        )
        if not row:
            return JSONResponse({"detail": "Unauthorized"}, 401)
        allowed = {"user": USER, "operator": USER | STAFF, "auditor": {"/metrics"}}
        if path not in allowed[row["role"]]:
            return JSONResponse({"detail": "Forbidden"}, 403)
        context = principal.set(row["subject"])
        try:
            response = await call_next(request)
            response.headers["Cache-Control"] = "no-store"
            return response
        finally:
            principal.reset(context)


def bind(conn, sid):
    conn.execute("INSERT INTO session_owners VALUES(?,?)", (sid, principal.get()))


def require(conn, sid):
    row = conn.execute(
        "SELECT owner FROM session_owners WHERE session=?", (sid,)
    ).fetchone()
    if (row[0] if row else "") != principal.get():
        raise HTTPException(404, "会话不存在")
