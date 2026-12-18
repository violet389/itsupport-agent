"""Versioned, read-only knowledge tools shared by the web agent and MCP."""

import json
import os

import httpx
from pydantic import BaseModel, ConfigDict

from model import provider_options, settings
from prompts import CHOOSE
from search import Search


def load_index():
    folder = os.getenv("DESK_BGE_DIR")
    if not folder:
        return Search()
    from semantic import BGE

    index = Search(BGE(folder), semantic=True)
    if directory := os.getenv("DESK_RERANK_DIR"):
        from adaptive import CrossEncoder

        index.cross = CrossEncoder(directory)
    return index


KB = load_index()


class Citation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str


def guide(doc_id):
    return next((d for d in KB.docs if d["id"] == doc_id), None)


def choose(issue, hits):
    ids = [h["id"] for h in hits] + ["NONE"]
    tool = {
        "type": "function",
        "function": {
            "name": "cite_guide",
            "description": "Read one matching guide",
            "parameters": {
                "type": "object",
                "properties": {"id": {"type": "string", "enum": ids}},
                "required": ["id"],
                "additionalProperties": False,
            },
        },
    }
    context = {
        "issue": issue[:400],
        "guides": [{k: h[k] for k in ("id", "title", "steps")} for h in hits],
    }
    endpoint, name, key = settings()
    options = provider_options(name)
    res = httpx.post(
        endpoint + "/chat/completions",
        headers={"Authorization": "Bearer " + key},
        json={
            "model": name,
            "temperature": 0,
            "max_tokens": 100,
            "messages": [
                {"role": "system", "content": CHOOSE},
                {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
            ],
            "tools": [tool],
            **options,
            "tool_choice": "auto"
            if options
            else {"type": "function", "function": {"name": "cite_guide"}},
        },
        timeout=30,
    )
    res.raise_for_status()
    calls = res.json()["choices"][0]["message"]["tool_calls"]
    if len(calls) != 1 or calls[0]["function"]["name"] != "cite_guide":
        raise ValueError("Unexpected tool")
    ref = Citation.model_validate_json(calls[0]["function"]["arguments"]).id
    if ref not in ids:
        raise ValueError("Unknown guide")
    return guide(ref) if ref != "NONE" else None
