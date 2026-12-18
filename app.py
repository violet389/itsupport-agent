import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

import access
import delivery
import memory
import observability
from prompts import VERSION
from team import MAX_JOBS, PlanError, team
from telemetry import Metrics
from toolbox import KB
from workflow import agent, model_enabled


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=400)
    session: str | None = Field(default=None, pattern="^[a-f0-9]{32}$")
    version: int = Field(default=0, ge=0)


class TeamMessage(BaseModel):
    capacity: int = Field(default=MAX_JOBS, ge=1, le=MAX_JOBS)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=400)


class IncomingTicket(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=2000)


class SaveDevice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session: str = Field(pattern="^[a-f0-9]{32}$")
    version: int = Field(ge=1)


class Feedback(SaveDevice):
    guide: str = Field(pattern=r"^[A-Z]{2,4}-[0-9]{2}$")
    outcome: Literal["solved", "failed"]


class Confirm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session: str = Field(pattern="^[a-f0-9]{32}$")
    request: str = Field(pattern="^[a-f0-9]{32}$")


class Revision(Confirm):
    version: int = Field(ge=1)
    fields: dict[str, str] = Field(min_length=1, max_length=5)


def make_app(db):
    api = FastAPI(title="ITSupport Agent · IT Service Desk")
    access.install(api)

    metrics = Metrics()
    router = None
    if directory := os.getenv("DESK_TICKETS_DIR"):
        from triage import from_directory

        router = from_directory(Path(directory))

    if folder := os.getenv("DESK_PUBLIC_DIR"):
        from advisory import attach

        attach(api, Path(folder), router)

    @api.post("/triage")
    def suggest_queue(ticket: IncomingTicket):
        """Return an advisory queue only. Never create or forward a ticket."""
        if router is None:
            raise HTTPException(503, "Local ticket classifier is disabled")
        return router.suggest(ticket.text)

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
        c.executescript(access.SCHEMA)
        c.executescript(delivery.SCHEMA)

    def load(c, sid):
        access.require(c, sid)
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
            "planner_enabled": os.getenv("DESK_PLANNER") == "1",
            "encoder": "bge-small-zh-v1.5" if KB.semantic else "hash",
            "prompt_version": VERSION,
            "model_enabled": os.getenv("DESK_LLM") == "1",
            "local_planner": os.getenv("DESK_LOCAL_AGENT") in {"1", "recovery", "auto"},
            "access_control": os.getenv("DESK_ACCESS_FILE") is not None,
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

    @api.post("/feedback")
    def feedback(
        body: Feedback, x_device_key: str = Header(min_length=40, max_length=64)
    ):
        with connect() as c:
            c.execute("BEGIN IMMEDIATE")
            version, state = load(c, body.session)
            if version != body.version:
                raise HTTPException(409, "会话已更新")
            memory.outcome(c, x_device_key, state, body.guide, body.outcome)
        return {"recorded": True}

    @api.post("/team")
    def triage(msg: TeamMessage):
        try:
            items = team.invoke(
                {"text": msg.text, "capacity": msg.capacity},
                {"max_concurrency": MAX_JOBS},
            )["results"]
        except PlanError as exc:
            raise HTTPException(422, str(exc)) from exc
        # Only reviewed child sessions are persisted. No ticket write or device recall.
        with connect() as c:
            for item in items:
                if "state" not in item:
                    continue
                s = item["state"]
                s["turns"] = memory.recent_turns(s)
                sid = secrets.token_hex(16)
                access.bind(c, sid)
                c.execute(
                    "INSERT INTO sessions VALUES (?,1,?)",
                    (sid, json.dumps(s, ensure_ascii=False)),
                )
                item["state"] = {**s, "session": sid, "version": 1}
        for item in items:
            if "state" in item:
                metrics.chat(item["state"])
                observability.record(item["state"])
        return {
            "items": items,
            "summary": [
                {
                    "index": i["index"],
                    "worker": i["worker"],
                    "outcome": i.get("state", {}).get("phase", i.get("error")),
                }
                for i in items
            ],
        }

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
        state.pop("decision", None)
        state.pop("experience", None)
        with connect() as c:
            similar = memory.matches(
                c, x_device_key, state.get("issue", msg.text), preferences, KB
            )
        for topic, match in similar.items():
            preferences[topic] = match["fields"]
        topic = state.get("topic")
        suggestion = preferences.get(topic, {})
        prior = state.pop("_offer", "")
        accepting = msg.text == "使用已存设备"
        if accepting and (
            not prior
            or state.get("phase") != "collect"
            or not secrets.compare_digest(
                prior, memory.offer(x_device_key, topic, suggestion, similar.get(topic))
            )
        ):
            raise HTTPException(409, "设备建议已变化或失效，请重新核对")
        prior_result = {}
        if accepting and not any(
            k in suggestion and suggestion[k] != v
            for k, v in state.get("fields", {}).items()
        ):
            with connect() as c:
                prior_result = memory.experience(c, x_device_key, topic, suggestion)
        new = agent.invoke(
            {
                **state,
                "experience": prior_result,
                "text": msg.text,
                "preferences": preferences,
                "recalled": suggestion,
            }
        )
        new.pop("preferences", None)
        new.pop("experience", None)
        recalled = new.pop("recalled", {})
        if new["phase"] != "collect":
            recalled = {}
        new["summary"] = memory.summarize(new)
        new["turns"] = memory.recent_turns(new)
        new["diagnostics"] = {
            "prompt": VERSION,
            "duration_ms": round(1000 * (time.perf_counter() - start), 2),
            "context_turns": len(new["turns"]),
            "model_enabled": model_enabled(new),
        }
        stored = dict(new)
        if recalled:
            current = new.get("topic")
            stored["_offer"] = memory.offer(
                x_device_key, current, recalled, similar.get(current)
            )
        payload = json.dumps(stored, ensure_ascii=False)
        with connect() as c:
            if accepting:
                c.execute("BEGIN IMMEDIATE")
                if not memory.still_allowed(
                    c, x_device_key, topic, suggestion, similar.get(topic)
                ):
                    raise HTTPException(409, "设备授权已更新，请重新核对")
            if msg.session:
                count = c.execute(
                    "UPDATE sessions SET version=version+1,state=? WHERE id=? AND version=?",
                    (payload, sid, version),
                ).rowcount
                if not count:
                    raise HTTPException(409, "会话已更新")
            else:
                access.bind(c, sid)
                c.execute("INSERT INTO sessions VALUES (?,1,?)", (sid, payload))
        metrics.chat(new)
        observability.record(new)
        return {
            "session": sid,
            "version": version + 1,
            **new,
            "recalled": recalled,
            "related_incident": similar.get(new.get("topic")) if recalled else None,
        }

    @api.patch("/draft")
    def revise(command: Revision):
        with connect() as c:
            c.execute("BEGIN IMMEDIATE")
            version, state = load(c, command.session)
            draft = state.get("draft", {})
            if (
                version != command.version
                or state.get("phase") != "draft"
                or draft.get("request") != command.request
            ):
                raise HTTPException(409, "草稿已变更或已提交")
            fields = {k: v.strip() for k, v in command.fields.items()}
            if fields.keys() != draft["fields"].keys() or not all(
                0 < len(v) <= 60 and v.isprintable() for v in fields.values()
            ):
                raise HTTPException(422, "请完整填写原有字段，每项限 60 字")
            # The previous approval token must never confirm an edited draft.
            draft.update(fields=fields, request=secrets.token_hex(16))
            state.update(
                fields=fields,
                trace=["revise", "draft"],
                reply="草稿已更新，请重新核对后确认。",
            )
            c.execute(
                "UPDATE sessions SET version=version+1,state=? WHERE id=?",
                (json.dumps(state, ensure_ascii=False), command.session),
            )
        return {"session": command.session, "version": version + 1, **state}

    @api.post("/ticket")
    def ticket_status(command: Confirm):
        with connect() as c:
            access.require(c, command.session)
            result = delivery.status(c, command.session, command.request)
        if not result:
            raise HTTPException(404, "未找到对应工单")
        return result

    @api.post("/confirm")
    def confirm(command: Confirm):
        with connect() as c:
            c.execute("BEGIN IMMEDIATE")
            access.require(c, command.session)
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
            delivery.enqueue(c, row.lastrowid)
            state["phase"] = "done"
            c.execute(
                "UPDATE sessions SET state=?, version=version+1 WHERE id=?",
                (json.dumps(state), command.session),
            )
        metrics.confirm(False)
        return {"ticket": row.lastrowid, "replayed": False}

    return api


app = make_app(os.getenv("DESK_DB", "desk.db"))
