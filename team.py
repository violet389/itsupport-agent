"""Bounded supervisor → isolated specialists → evidence review."""

import operator
import re
import time
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send
from pydantic import BaseModel, ConfigDict, Field

from routing import classify
from toolbox import guide
from workflow import SERVICE, agent, model_enabled

MAX_JOBS = 4


class Assignment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    index: int = Field(ge=0, lt=MAX_JOBS)
    text: str = Field(min_length=1, max_length=400)
    topic: str | None
    method: str
    cosine: float | None = None
    margin: float | None = None


class TeamState(TypedDict, total=False):
    text: str
    jobs: list[Assignment]
    capacity: int
    reports: Annotated[list, operator.add]
    results: list


class PlanError(ValueError):
    pass


def plan(text):
    clauses = [
        s.strip(" ，,")
        for s in re.split(r"[;；。\n]+|另外|同时|还有", text)
        if s.strip(" ，,")
    ]
    if not 1 <= len(clauses) <= MAX_JOBS:
        raise PlanError("每次请提交 1 至 4 项需求，用分号或换行分隔。")
    jobs = []
    for i, clause in enumerate(clauses):
        choice = classify(clause)
        jobs.append(
            Assignment(
                index=i,
                text=clause,
                topic=choice.topic,
                method=choice.method,
                cosine=choice.cosine,
                margin=choice.margin,
            )
        )
    return jobs


def supervise(state):
    jobs = plan(state["text"])
    if len(jobs) > state.get("capacity", MAX_JOBS):
        raise PlanError("拆分后超过四项，请减少本次提交的事项。")
    return {"jobs": jobs}


def dispatch(state):
    # Never pass the shared graph state, sibling text or device credentials.
    return [Send("specialist", job.model_dump()) for job in state["jobs"]]


def specialist(data):
    job = Assignment.model_validate(data)
    state = None
    elapsed = 0
    error = "clarify"
    if job.topic:
        start = time.perf_counter()
        try:
            state = agent.invoke(
                {"topic": job.topic, "text": job.text, "specialist": job.topic}
            )
            error = None
        except Exception:
            # Isolate a failed branch. Never return exception details to the client.
            error = "unavailable"
        elapsed = round((time.perf_counter() - start) * 1000, 2)
    return {
        "reports": [{"index": job.index, "state": state, "error": error, "ms": elapsed}]
    }


def valid(job, s):
    if (
        not job.topic
        or not isinstance(s, dict)
        or s.get("specialist") != job.topic
        or s.get("topic") != job.topic
    ):
        return False
    if (
        s.get("issue") != job.text
        or s.get("text") != job.text
        or s.get("phase") not in {"collect", "guide", "clarify", "draft"}
    ):
        return False
    fields = s.get("fields", {})
    if not set(fields) <= set(SERVICE[job.topic][1]) or any(
        v not in job.text for v in fields.values()
    ):
        return False
    for ref in s.get("sources", []):
        original = guide(ref.get("id"))
        if (
            not original
            or original["topic"] != job.topic
            or original["steps"] != ref.get("steps")
        ):
            return False
    if s["phase"] == "draft":
        draft = s.get("draft", {})
        return (
            bool(draft.get("request"))
            and draft.get("type") == SERVICE[job.topic][0]
            and draft.get("fields") == fields
            and draft.get("issue") == job.text
            and set(fields) == set(SERVICE[job.topic][1])
        )
    return not s.get("draft")


def review(state):
    results = []
    for job in state["jobs"]:
        matches = [r for r in state["reports"] if r["index"] == job.index]
        row = matches[0] if len(matches) == 1 else {}
        result = {
            "index": job.index,
            "text": job.text,
            "topic": job.topic,
            "routing": {
                "method": job.method,
                "cosine": job.cosine,
                "margin": job.margin,
            },
            "role": SERVICE[job.topic][0] if job.topic else "待澄清",
        }
        s = row.get("state")
        try:
            accepted = valid(job, s) and isinstance(s.get("trace"), list)
        except (TypeError, AttributeError, KeyError):
            accepted = False
        if accepted:
            s["trace"] = ["supervisor", job.topic] + s["trace"] + ["review"]
            s["diagnostics"] = {
                "duration_ms": row["ms"],
                "model_enabled": model_enabled(s),
                "prompt": "team-2",
                "context_turns": 1,
            }
            result["state"] = s
        else:
            result["error"] = row.get("error") or "rejected"
        results.append(result)
    return {"results": results}


def build_team():
    graph = StateGraph(TeamState)
    graph.add_node("supervisor", supervise)
    graph.add_node("specialist", specialist)
    graph.add_node("review", review)
    graph.add_edge(START, "supervisor")
    graph.add_conditional_edges("supervisor", dispatch, ["specialist"])
    graph.add_edge("specialist", "review")
    graph.add_edge("review", END)
    return graph.compile()


team = build_team()
