"""Per-process counters. Do not store request data, device keys or arbitrary labels."""

from collections import Counter, deque
from math import ceil
from threading import Lock


class Metrics:
    def __init__(self):
        self.lock = Lock()
        self.timings = deque(maxlen=256)
        self.counts = Counter()

    def chat(self, state):
        with self.lock:
            self.counts["chat"] += 1
            self.timings.append(state["diagnostics"]["duration_ms"])
            for step in (
                "model_extract",
                "model_fallback",
                "cite_guide",
                "tool_fallback",
                "semantic_route",
                "clarify_connection",
                "abstain",
                "no_match",
                "recall_device",
                "draft",
                "plan",
                "incident_match",
                "status_unavailable",
                "route_unavailable",
                "search_unavailable",
                "refine",
                "planner_fallback",
                "handoff",
                "local_plan",
                "requery",
                "retry_search",
                "recover_search",
                "avoid_repeat",
            ):
                if step in state["trace"]:
                    self.counts[step] += 1
            for key in ("calls", "tokens"):
                if key in state.get("decision", {}):
                    self.counts["local_" + key] += state["decision"][key]

    def confirm(self, replay):
        with self.lock:
            self.counts["replayed" if replay else "created"] += 1

    def snapshot(self):
        with self.lock:
            values = sorted(self.timings)
            return {
                "counts": dict(self.counts),
                "window": len(values),
                "chat_p95_ms": values[ceil(len(values) * 0.95) - 1] if values else None,
            }
