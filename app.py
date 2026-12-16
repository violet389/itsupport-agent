import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

import memory
from prompts import VERSION
from telemetry import Metrics
from toolbox import KB
from workflow import agent


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=400)
    session: str | None = Field(default=None, pattern="^[a-f0-9]{32}$")
    version: int = Field(default=0, ge=0)


class SaveDevice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session: str = Field(pattern="^[a-f0-9]{32}$")
    version: int = Field(ge=1)


class Confirm(BaseModel):
    session: str = Field(pattern="^[a-f0-9]{32}$")
    request: str = Field(pattern="^[a-f0-9]{32}$")


def make_app(db):
    api = FastAPI(title="ITSupport Agent · IT Service Desk")

    metrics = Metrics()

    @api.get("/metrics")
    def stats():
        return metrics.snapshot()

    @contextmanager
    def connect():
        con = sqlite3.connect(db, timeout=10)
        try:
            with con:
                yield con
        finally:
            con.close()

    with connect() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY, version INTEGER, state TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS tickets (
            id INTEGER PRIMARY KEY, session TEXT UNIQUE NOT NULL, request TEXT UNIQUE NOT NULL,
            payload TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP
        );""")

        c.executescript(memory.SCHEMA)

    def load(c, sid):
        row = c.execute(
            "SELECT version,state FROM sessions WHERE id=?", (sid,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "会话不存在")
        return row[0], json.loads(row[1])

    @api.get("/")
    def index():
        return FileResponse(Path(__file__).with_name("index.html"))

    @api.get("/health")
    def health():
        with connect() as c:
            c.execute("SELECT 1 FROM sessions LIMIT 1")
        return {
            "status": "ok",
            "encoder": "bge-small-zh-v1.5" if KB.semantic else "hash",
            "prompt_version": VERSION,
            "model_enabled": os.getenv("DESK_LLM") == "1",
        }

    @api.post("/memory")
    def save_device(
        body: SaveDevice,
        x_device_key: str | None = Header(default=None, min_length=40, max_length=64),
    ):
        with connect() as c:
            c.execute("BEGIN IMMEDIATE")
            v, state = load(c, body.session)
            if v != body.version:
                raise HTTPException(409, "请先核对最新信息")
            return memory.remember(c, x_device_key, state)

    @api.delete("/memory")
    def forget_devices(x_device_key: str = Header(min_length=40, max_length=64)):
        with connect() as c:
            memory.forget(c, x_device_key)
        return {"forgotten": True}

    @api.post("/chat")
    def chat(
        msg: Message,
        x_device_key: str | None = Header(default=None, min_length=40, max_length=64),
    ):
        start = time.perf_counter()
        sid = msg.session or secrets.token_hex(16)
        with connect() as c:
            version, state = load(c, sid) if msg.session else (0, {})
            preferences = memory.recall(c, x_device_key) if x_device_key else {}
        if version != msg.version or state.get("phase") in {"done", "closed"}:
            raise HTTPException(409, "会话已更新或结束，请重新开始")
        # No SQLite write lock while inference is in flight.
        # Preferences cannot enter the model prompt or the stored session until accepted.
        state.pop("recalled", None)
        suggestion = preferences.get(state.get("topic"), {})
        new = agent.invoke(
            {
                **state,
                "text": msg.text,
                "preferences": preferences,
                "recalled": suggestion,
            }
        )
        new.pop("preferences", None)
        recalled = new.pop("recalled", {})
        if new["phase"] != "collect":
            recalled = {}
        new["turns"] = memory.recent_turns(new)
        new["diagnostics"] = {
            "prompt": VERSION,
            "duration_ms": round(1000 * (time.perf_counter() - start), 2),
            "context_turns": len(new["turns"]),
            "model_enabled": os.getenv("DESK_LLM") == "1",
        }
        payload = json.dumps(new, ensure_ascii=False)
        with connect() as c:
            if msg.session:
                count = c.execute(
                    "UPDATE sessions SET version=version+1,state=? WHERE id=? AND version=?",
                    (payload, sid, version),
                ).rowcount
                if not count:
                    raise HTTPException(409, "会话已更新")
            else:
                c.execute("INSERT INTO sessions VALUES (?,1,?)", (sid, payload))
        metrics.chat(new)
        return {"session": sid, "version": version + 1, **new, "recalled": recalled}

    @api.post("/confirm")
    def confirm(command: Confirm):
        with connect() as c:
            c.execute("BEGIN IMMEDIATE")
            old = c.execute(
                "SELECT id FROM tickets WHERE session=? AND request=?",
                (command.session, command.request),
            ).fetchone()
            if old:
                metrics.confirm(True)
                return {"ticket": old[0], "replayed": True}
            _, state = load(c, command.session)
            draft = state.get("draft", {})
            if state["phase"] != "draft" or draft.get("request") != command.request:
                raise HTTPException(409, "草稿不存在或已失效")
            row = c.execute(
                "INSERT INTO tickets(session,request,payload) VALUES (?,?,?)",
                (
                    command.session,
                    command.request,
                    json.dumps(draft, ensure_ascii=False),
                ),
            )
            state["phase"] = "done"
            c.execute(
                "UPDATE sessions SET state=?, version=version+1 WHERE id=?",
                (json.dumps(state), command.session),
            )
        metrics.confirm(False)
        return {"ticket": row.lastrowid, "replayed": False}

    return api


app = make_app(os.getenv("DESK_DB", "desk.db"))
