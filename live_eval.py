"""One request per check. Never read sessions or permit ticket writes."""

import argparse
import json
import os
import time

import httpx

from model import ask
from prompts import EXTRACT, VERSION, routing_input
from toolbox import KB, choose
from workflow import SERVICE


def check(case):
    result = {
        "model": os.environ["AGENT_MODEL"],
        "case": case,
        "version": VERSION,
        "ok": False,
    }
    start = time.monotonic()
    try:
        if case == "extract":
            text = "投影仪无信号 会议室=A301 型号=PX8"
            answer, usage = ask(
                EXTRACT, routing_input({"text": text}, SERVICE, None), 500
            )
            result["ok"] = answer == {
                "topic": "projector",
                "fields": {"会议室": "A301", "型号": "PX8"},
            }
            result["completion_tokens"] = usage.get("completion_tokens")
        elif case == "cite":
            text = "HDMI 无信号"
            hit = choose(text, KB.lookup(text, "projector"))
            result["ok"] = bool(hit and hit["id"] == "AV-01")
        else:
            raise ValueError("Unknown case")
    except httpx.HTTPStatusError as exc:
        result["http_status"] = exc.response.status_code
    except (
        httpx.HTTPError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
    ) as exc:
        result["error"] = type(exc).__name__
    return dict(result, ms=round((time.monotonic() - start) * 1000))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=["extract", "cite"])
    print(json.dumps(check(parser.parse_args().case)))
