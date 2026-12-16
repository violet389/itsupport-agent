"""Explicit device recall. Keep long-lived preferences separate from support records."""

import hashlib
import json
import secrets
import time

from fastapi import HTTPException

TTL = 30 * 86400
DEVICE_FIELDS = {
    "projector": ("会议室", "型号"),
    "printer": ("位置", "编号"),
    "network": ("位置",),
    "audio": ("位置",),
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    owner TEXT NOT NULL, topic TEXT NOT NULL, fields TEXT NOT NULL, expires INTEGER NOT NULL,
    PRIMARY KEY(owner,topic)
);
CREATE INDEX IF NOT EXISTS device_expiry ON devices(expires);
"""


def digest(key):
    return hashlib.sha256(key.encode()).hexdigest()


def recall(c, key):
    if not key:
        return {}
    now = int(time.time())
    c.execute("DELETE FROM devices WHERE expires<=?", (now,))
    rows = c.execute(
        "SELECT topic,fields FROM devices WHERE owner=? AND expires>?",
        (digest(key), now),
    )
    return {topic: json.loads(fields) for topic, fields in rows}


def remember(c, key, state):
    topic = state.get("topic")
    if topic not in DEVICE_FIELDS or state["phase"] not in {"guide", "draft", "done"}:
        raise HTTPException(409, "需要先核对完整的设备信息")
    data = {k: state["fields"][k] for k in DEVICE_FIELDS[topic]}
    key = key or secrets.token_urlsafe(32)
    expires = int(time.time()) + TTL
    c.execute(
        "INSERT OR REPLACE INTO devices VALUES (?,?,?,?)",
        (digest(key), topic, json.dumps(data, ensure_ascii=False), expires),
    )
    return {"key": key, "topic": topic, "fields": data, "expires": expires}


def forget(c, key):
    c.execute("DELETE FROM devices WHERE owner=?", (digest(key),))


def recent_turns(state):
    return (
        state.get("turns", [])
        + [{"user": state["text"][:120], "phase": state["phase"]}]
    )[-3:]
