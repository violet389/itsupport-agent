"""Opt-in aggregate traces. No automatic prompt, headers or tool argument capture."""

import os
from functools import lru_cache


@lru_cache(maxsize=1)
def backend():
    from langfuse import Langfuse

    return Langfuse(
        public_key=os.environ["LANGFUSE_PUBLIC_KEY"],
        secret_key=os.environ["LANGFUSE_SECRET_KEY"],
        base_url=os.environ["LANGFUSE_BASE_URL"],
    )


def record(state):
    if os.getenv("DESK_LANGFUSE") != "1":
        return False
    allowed = {
        "supervisor",
        "replan_local",
        "review",
        "plan",
        "status",
        "search",
        "cross_rank",
        "refine",
        "rewrite",
        "draft",
        "collect",
        "clarify",
        "cite_guide",
        "handoff",
        "low_evidence",
        "tool_fallback",
        "planner_fallback",
    }
    try:
        meta = {
            "phase": state["phase"],
            "stages": [x for x in state["trace"] if x in allowed],
            "ms": state["diagnostics"]["duration_ms"],
            "citations": len(state.get("sources", [])),
        }
        with backend().start_as_current_observation(
            name="support.run", as_type="span", metadata=meta
        ):
            for stage in meta["stages"]:
                with backend().start_as_current_observation(
                    name="support." + stage, as_type="span"
                ):
                    pass
        return True
    except Exception:
        return False
