"""Only the confirm endpoint can commit a ticket. The graph produces drafts."""

import os
import re
import secrets
from typing import TypedDict

import httpx
from langgraph.graph import END, START, StateGraph

from model import ask
from planner import resolve
from prompts import EXTRACT, routing_input
from routing import classify, hints, projection
from toolbox import KB, choose

SERVICE = {
    "projector": ("投影仪报修", ["会议室", "型号"]),
    "printer": ("打印机报修", ["位置", "编号"]),
    "network": ("办公网络", ["位置"]),
    "audio": ("会议音频", ["位置"]),
    "software": ("软件申请", ["软件", "用途"]),
}


class State(TypedDict, total=False):
    text: str
    issue: str
    topic: str
    specialist: str
    fields: dict
    phase: str
    sources: list
    guides_seen: list
    followup: bool
    clarifying: bool
    reply: str
    trace: list
    draft: dict
    escalate: bool
    turns: list
    summary: dict
    recovery: bool
    preferences: dict
    recalled: dict
    decision: dict
    experience: dict


def model_enabled(s):
    return (
        not s.get("recovery")
        and os.getenv("DESK_LLM") == "1"
        and (not s.get("specialist") or os.getenv("DESK_TEAM_LLM") == "1")
    )


def route(s):
    text = s["text"]
    if text in {"取消", "结束", "解决了", "已解决"}:
        return {
            "phase": "closed",
            "draft": {},
            "reply": "会话已结束，没有提交工单。",
            "trace": ["close"],
        }
    if s.get("phase") == "draft":
        return {
            "reply": "请核对下方草稿，点击确认或取消。",
            "trace": ["await_confirmation"],
        }
    topic = s.get("topic")
    fields = s.get("fields", {}).copy()
    trace = ["route"]
    try:
        if KB.cross and not topic:
            from adaptive import rank, rewrite

            hits = rank(KB, rewrite(text))
            suggestion = classify(text)
            if suggestion.topic:
                topic = suggestion.topic
            elif suggestion.method == "conflict":
                hits = []
        else:
            hits = [] if topic else KB.lookup(text)
    except (RuntimeError, ValueError, OSError):
        if os.getenv("DESK_PLANNER") != "1" and not KB.cross:
            raise
        trace.append("route_unavailable")
        hits = []
        try:
            topic = classify(text).topic
        except (RuntimeError, ValueError, OSError):
            topic = None
    if not topic and hits:
        words = tokens_for_routing(text, hits[0])
        semantic_match = hits[0].get("cosine", 0) >= 0.55 and (
            len(hits) == 1
            or hits[0]["score"] - hits[1]["score"] >= 0.025
            or hits[0]["topic"] == hits[1]["topic"]
        )
        if words or semantic_match:
            if semantic_match and not words:
                trace.append("semantic_route")
            topic = hits[0]["topic"]
    if model_enabled(s):
        try:
            scoped = s.get("specialist")
            prompt = (
                EXTRACT
                if not scoped
                else EXTRACT
                + "\nYou are the "
                + scoped
                + " specialist. Extract only the fields of this assigned service. Never change the topic."
            )
            result, _ = ask(
                prompt,
                routing_input(
                    s, {scoped: SERVICE[scoped]} if scoped else SERVICE, topic
                ),
            )
            if not topic and result.get("topic") in SERVICE:
                topic = result["topic"]
            for k, v in result.get("fields", {}).items():
                if (
                    topic
                    and k in SERVICE[topic][1]
                    and isinstance(v, str)
                    and v
                    and v in text
                ):
                    fields[k] = v[:60]
            trace.append("model_extract")
        except (
            KeyError,
            ValueError,
            TypeError,
            AttributeError,
            IndexError,
            httpx.HTTPError,
        ):
            trace.append("model_fallback")
    if not topic:
        return {
            "phase": "unknown",
            "trace": trace,
            "reply": "请说明涉及的设备或软件。我能处理投影、打印、办公网络、会议音频和软件申请。",
        }
    labels = SERVICE[topic][1]
    for k in labels:
        match = re.search(
            k + r"(?:\s*[:：=是]\s*|\s+|(?=[A-Za-z0-9]))([^\s，。,;；]{1,60})", text
        )
        if match and match[1] not in {"是", "的", "里", "内"}:
            fields[k] = match[1]
    if topic == "software" and "软件" not in fields:
        product = re.search("Office|Visio|Excel", text, re.IGNORECASE)
        if product:
            fields["软件"] = product[0]
    # Only re-use details when the user explicitly selects the remembered device.
    recalled = (
        s.get("preferences", {}).get(topic, {})
        if not s.get("topic")
        else s.get("recalled", {})
    )
    if text == "使用已存设备" and recalled:
        fields = {**recalled, **fields}
        trace.append("recall_device")
        recalled = {}
    if all(k in fields for k in labels):
        recalled = {}
    escalate = (
        s.get("escalate", False)
        or (s.get("phase") == "guide" and "不行" in text)
        or any(
            w in text
            for w in (
                "仍未解决",
                "没解决",
                "未解决",
                "还不行",
                "提交工单",
                "转人工",
            )
        )
    )
    return {
        "topic": topic,
        "recalled": recalled,
        "fields": fields,
        "trace": trace,
        "phase": "routed",
        "followup": s.get("phase") == "guide",
        "clarifying": s.get("phase") == "clarify",
        "issue": s.get("issue", text),
        "escalate": escalate,
    }


def tokens_for_routing(text, hit):
    lower = text.lower()
    return [
        key
        for key in hit["keywords"].lower().split()
        if key in lower
        or (
            not key.isascii()
            and any(key[i : i + 2] in lower for i in range(len(key) - 1))
        )
    ]


def collect(s):
    labels = SERVICE[s["topic"]][1]
    missing = [k for k in labels if not s["fields"].get(k)]
    if missing:
        return {
            "phase": "collect",
            "reply": "请补充以下信息，用空格分隔："
            + "  ".join(k + "=…" for k in missing),
            "trace": s["trace"] + ["collect"],
        }
    return {"phase": "ready", "trace": s["trace"] + ["validate"]}


def retrieve(s):
    if os.getenv("DESK_LOCAL_AGENT") == "1" and not s.get("recovery"):
        from decision import run

        return run(s)
    if s.get("experience", {}).get("outcome") == "failed":
        prior = s["experience"]["id"]
        return resolve(
            {
                **s,
                "trace": s["trace"] + ["avoid_repeat"],
                "guides_seen": s.get("guides_seen", []) + [prior],
            },
            False,
        )
    if os.getenv("DESK_LOCAL_AGENT") in {"auto", "recovery"} and not s.get("recovery"):
        from decision import recover

        return recover(s, retry_transient=os.getenv("DESK_LOCAL_AGENT") == "auto")
    if s["topic"] == "projector":
        count, mode = projection(s["text"])
        if not count:
            count, mode = projection(s["issue"])
        if count > 1 or (count and not mode):
            return resolve(s, model_enabled(s))
    if os.getenv("DESK_PLANNER") == "1" or KB.cross or s.get("recovery"):
        return resolve(s, model_enabled(s))
    seen = s.get("guides_seen", [])
    query = s["issue"]
    if s.get("followup"):
        query += " " + s["text"]
    cues = [hint for topic, hint in hints(query) if topic == s["topic"]]
    expanded = (
        query + " " + cues[0] if len(cues) == 1 and s.get("specialist") else query
    )
    hits = [
        hit for hit in KB.lookup(expanded, s["topic"], k=3) if hit["id"] not in seen
    ]
    if (
        s["topic"] == "projector"
        and not seen
        and len(hits) == 2
        and "cosine" in hits[0]
        and hits[0]["score"] - hits[1]["score"] < 0.015
    ):
        preferred = (
            {"有线连接": "AV-01", "无线投屏": "AV-02"}.get(s["text"])
            if s.get("clarifying")
            else None
        )
        if not preferred:
            return {
                "phase": "clarify",
                "sources": [],
                "trace": s["trace"] + ["clarify_connection"],
                "reply": "请确认投影方式，选择「有线连接」或「无线投屏」，也可以转人工。",
            }
        hits = [h for h in hits if h["id"] == preferred]
        query += " " + s["text"]
    if not hits:
        return {
            "sources": [],
            "phase": "guide",
            "reply": "未找到其他匹配的手册，请补充故障现象或选择转人工。",
            "trace": s["trace"] + ["no_match"],
        }
    ref = hits[0]
    trace = s["trace"] + (["expand_query"] if expanded != query else []) + ["retrieve"]
    if model_enabled(s):
        try:
            ref = choose(query, hits)
            trace.append("cite_guide")
        except (
            KeyError,
            TypeError,
            IndexError,
            AttributeError,
            ValueError,
            httpx.HTTPError,
        ):
            trace.append("tool_fallback")
    if not ref:
        return {
            "sources": [],
            "phase": "guide",
            "reply": "手册证据不足。可转人工核对。",
            "trace": trace + ["abstain"],
        }
    return {
        "sources": [ref],
        "guides_seen": seen + [ref["id"]],
        "phase": "guide",
        "reply": ref["steps"] + " 若仍有问题，可以转人工。",
        "trace": trace + [ref["id"]],
    }


def draft(s):
    ticket = {
        "request": secrets.token_hex(16),
        "type": SERVICE[s["topic"]][0],
        "issue": s["issue"],
        "fields": s["fields"],
        "guides": s.get("guides_seen", []),
        "feedback": s["text"],
    }
    return {
        "phase": "draft",
        "draft": ticket,
        "trace": s["trace"] + ["draft"],
        "reply": "已生成草稿，确认后才会创建工单。",
    }


def graph():
    g = StateGraph(State)
    for f in [route, collect, retrieve, draft]:
        g.add_node(f.__name__, f)
    g.add_edge(START, "route")
    g.add_conditional_edges(
        "route", lambda s: "collect" if s["phase"] == "routed" else END
    )

    def after_collect(s):
        if s["phase"] != "ready":
            return END
        return "draft" if s["escalate"] or s["topic"] == "software" else "retrieve"

    g.add_conditional_edges("collect", after_collect)
    g.add_edge("draft", END)
    g.add_edge("retrieve", END)
    return g.compile()


agent = graph()
