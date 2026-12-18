"""Explicit device recall. Keep long-lived preferences separate from support records."""

import hashlib
import json
import secrets
import time

from fastapi import HTTPException

from access import principal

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
CREATE TABLE IF NOT EXISTS incidents(owner TEXT,topic TEXT,description TEXT,fields TEXT,expires INTEGER,
 PRIMARY KEY(owner,topic,description,fields));
CREATE TABLE IF NOT EXISTS outcomes(owner TEXT,topic TEXT,fields TEXT,guide TEXT,outcome TEXT,expires INTEGER,
 PRIMARY KEY(owner,topic,fields,guide));
"""


def digest(key):
    if principal.get():
        key = principal.get() + "\0" + key
    return hashlib.sha256(key.encode()).hexdigest()


def offer(key, topic, fields, incident):
    if not key or not fields:
        return ""
    body = [key, topic, fields, incident.get("symptom") if incident else None]
    return digest(json.dumps(body, sort_keys=True, ensure_ascii=False))


def still_allowed(c, key, topic, fields, incident):
    now = int(time.time())
    active = c.execute(
        "SELECT fields FROM devices WHERE owner=? AND topic=? AND expires>?",
        (digest(key), topic, now),
    ).fetchone()
    if not active:
        return False
    if not incident:
        return json.loads(active[0]) == fields
    rows = c.execute(
        "SELECT fields FROM incidents WHERE owner=? AND topic=? AND description=? AND expires>?",
        (digest(key), topic, incident["symptom"], now),
    )
    return any(json.loads(row[0]) == fields for row in rows)


def recall(c, key):
    if not key:
        return {}
    now = int(time.time())
    c.execute("DELETE FROM devices WHERE expires<=?", (now,))
    c.execute("DELETE FROM incidents WHERE expires<=?", (now,))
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
    if state.get("issue"):
        import re

        # Retain symptom phrases only, never a free-form transcript.
        pattern = r"无法连接|打不开|无信号|没画面|黑屏|无线投屏|有线连接|投影|离线|脱机|队列|卡纸|打印|不出纸|断网|掉线|办公网|WiFi|无法上网|麦克风|静音|听不见|没有声音|话筒|耳机"
        label = " ".join(
            dict.fromkeys(re.findall(pattern, state["issue"], re.IGNORECASE))
        )[:96]
        if label:
            owner = digest(key)
            c.execute(
                "INSERT OR REPLACE INTO incidents VALUES(?,?,?,?,?)",
                (owner, topic, label, json.dumps(data, ensure_ascii=False), expires),
            )
            c.execute(
                "DELETE FROM incidents WHERE owner=? AND rowid NOT IN (SELECT rowid FROM incidents WHERE owner=? ORDER BY rowid DESC LIMIT 24)",
                (owner, owner),
            )
    return {"key": key, "topic": topic, "fields": data, "expires": expires}


def forget(c, key):
    c.execute("DELETE FROM devices WHERE owner=?", (digest(key),))
    c.execute("DELETE FROM incidents WHERE owner=?", (digest(key),))
    c.execute("DELETE FROM outcomes WHERE owner=?", (digest(key),))


def outcome(c, key, state, ref, result):
    topic = state.get("topic")
    fields = state.get("fields", {})
    if (
        not key
        or topic not in DEVICE_FIELDS
        or state.get("phase") != "guide"
        or ref not in [s["id"] for s in state.get("sources", [])]
    ):
        raise HTTPException(409, "需要已授权设备与当前会话的手册")
    if recall(c, key).get(topic) != fields:
        raise HTTPException(409, "设备未授权或已变更")
    c.execute("DELETE FROM outcomes WHERE expires<=?", (int(time.time()),))
    c.execute(
        "INSERT OR REPLACE INTO outcomes VALUES(?,?,?,?,?,?)",
        (
            digest(key),
            topic,
            json.dumps(fields, sort_keys=True),
            ref,
            result,
            int(time.time()) + TTL,
        ),
    )


def experience(c, key, topic, fields):
    if (
        not key
        or not fields
        or topic not in DEVICE_FIELDS
        or recall(c, key).get(topic) != fields
    ):
        return {}
    row = c.execute(
        "SELECT guide,outcome FROM outcomes WHERE owner=? AND topic=? AND fields=? AND expires>? ORDER BY rowid DESC LIMIT 1",
        (digest(key), topic, json.dumps(fields, sort_keys=True), int(time.time())),
    ).fetchone()
    return {"id": row[0], "outcome": row[1]} if row else {}


def matches(c, key, query, allowed, kb):
    if not key or not allowed or not kb.semantic:
        return {}
    records = c.execute(
        "SELECT topic,description,fields FROM incidents WHERE owner=? AND expires>? ORDER BY rowid DESC LIMIT 24",
        (digest(key), int(time.time())),
    ).fetchall()
    records = [r for r in records if r[0] in allowed]
    if not records:
        return {}
    vectors = kb.vectors(
        [query]
        + [
            label + " " + " ".join(json.loads(fields).values())
            for _, label, fields in records
        ]
    )
    ranked = sorted(zip(vectors[1:] @ vectors[0], records), key=lambda item: -item[0])
    best = {}
    for score, (topic, label, fields) in ranked:
        if score >= 0.48:
            best.setdefault(
                topic,
                {
                    "symptom": label,
                    "fields": json.loads(fields),
                    "score": round(float(score), 4),
                },
            )
    return best


def summarize(state):
    prev = state.get("summary", {})
    turns = state.get("turns", [])
    if len(turns) < 3:
        return prev
    phases = prev.get("phases", {}).copy()
    phase = turns[0]["phase"]
    phases[phase] = phases.get(phase, 0) + 1
    return {
        "archived": prev.get("archived", 0) + 1,
        "topic": state.get("topic"),
        "phases": phases,
        "guides": state.get("guides_seen", [])[:6],
        "provided": sorted(state.get("fields", {})),
    }


def recent_turns(state):
    return (
        state.get("turns", [])
        + [{"user": state["text"][:120], "phase": state["phase"]}]
    )[-3:]
