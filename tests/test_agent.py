"""Verify session boundaries, tool policies and the real stdio transport."""

import asyncio
import json
import sqlite3
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

import toolbox
import workflow
from app import make_app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("DESK_LLM", raising=False)
    with TestClient(make_app(tmp_path / "desk.db")) as c:
        yield c


def message(c, text, state=None, headers=None):
    payload = {"text": text}
    if state:
        payload.update(ref(state))
    r = c.post("/chat", json=payload, headers=headers or {})
    r.raise_for_status()
    return r.json()


def ref(state):
    return {k: state[k] for k in ("session", "version")}


def save(c):
    s = message(c, "打印机离线 位置=西楼 编号=PR7")
    assert s["phase"] == "guide"
    r = c.post("/memory", json=ref(s))
    assert r.status_code == 200
    return {"X-Device-Key": r.json()["key"]}


def test_opt_in_reuse_and_forget(client):
    headers = save(client)
    assert not message(client, "打印机离线")["recalled"]
    assert not message(client, "打印机离线", headers={"X-Device-Key": "Z" * 43})[
        "recalled"
    ]
    assert not message(client, "投影仪无信号", headers=headers)["recalled"]
    scenario = message(client, "打印机离线", headers=headers)
    assert scenario["phase"] == "collect" and not scenario["fields"]
    assert scenario["recalled"]["编号"] == "PR7"
    guide = message(client, "使用已存设备", scenario, headers)
    assert guide["phase"] == "guide" and guide["fields"]["位置"] == "西楼"
    assert client.delete("/memory", headers=headers).status_code == 200
    assert not message(client, "打印机离线", headers=headers)["recalled"]


@pytest.mark.parametrize("change", ["key", "forgotten", "changed", "during_request"])
def test_recall_requires_exact_preview(client, monkeypatch, change):
    heads = save(client)
    s = message(client, "打印机离线", headers=heads)
    assert "_offer" not in s and s["recalled"]["编号"] == "PR7"
    if change == "key":
        heads = save(client)  # identical fields under a different owner
    elif change == "forgotten":
        client.delete("/memory", headers=heads).raise_for_status()
    elif change == "changed":
        newer = message(client, "打印机离线 位置=东楼 编号=PR8")
        client.post("/memory", headers=heads, json=ref(newer)).raise_for_status()
    else:
        original = workflow.agent.invoke

        def revoke(*args, **kwargs):
            client.delete("/memory", headers=heads).raise_for_status()
            return original(*args, **kwargs)

        monkeypatch.setattr(workflow.agent, "invoke", revoke)
    r = client.post("/chat", json={**ref(s), "text": "使用已存设备"}, headers=heads)
    assert r.status_code == 409 and "PR" not in r.text
    assert message(client, "位置=南楼 编号=P9", s)["fields"]["编号"] == "P9"


def test_expiry(client, tmp_path):
    headers = save(client)
    with sqlite3.connect(tmp_path / "desk.db") as db:
        row = db.execute("select owner, fields from devices").fetchone()
        assert row[0] != headers["X-Device-Key"] and set(json.loads(row[1])) == {
            "位置",
            "编号",
        }
        db.execute("update devices set expires=1")
    assert not message(client, "打印机离线", headers=headers)["recalled"]


def test_no_preference_in_unrelated_session(client, tmp_path):
    heads = save(client)
    s = message(client, "打印机离线", headers=heads)
    message(client, "取消", s, heads)
    with sqlite3.connect(tmp_path / "desk.db") as c:
        state = c.execute(
            "select state from sessions where id=?", (s["session"],)
        ).fetchone()[0]
        assert "PR7" not in state


def test_reject_partial_or_stale(client):
    s = message(client, "投影仪黑屏")
    assert client.post("/memory", json=ref(s)).status_code == 409
    message(client, "型号=PX8 会议室=A1", s)
    assert client.post("/memory", json=ref(s)).status_code == 409


def test_context_window(client):
    s = message(client, "投影仪无信号")
    for n in range(6):
        s = message(client, str(n) * 210, s)
    assert len(s["turns"]) == 3 and s["turns"][0]["user"] == "3" * 120
    assert s["topic"] == "projector" and s["issue"] == "投影仪无信号"
    assert client.get("/health").json()["prompt_version"] == "desk-2.0"


@pytest.mark.parametrize(
    "tool,ref,status",
    [
        ("cite_guide", "AV-01", "cite_guide"),
        ("cite_guide", "NONE", "abstain"),
        ("create_ticket", "AV-01", "tool_fallback"),
        ("cite_guide", "PR-01", "tool_fallback"),
    ],
)
def test_restricted_tool(client, monkeypatch, tool, ref, status):
    monkeypatch.setenv("DESK_LLM", "1")
    for k in ("AGENT_BASE_URL", "AGENT_MODEL", "AGENT_API_KEY"):
        monkeypatch.setenv(k, "mock")
    monkeypatch.setattr(workflow, "ask", lambda *a: ({"topic": "projector"}, {}))

    def reply(url, **kw):
        req = kw["json"]
        assert req["tools"][0]["function"]["name"] == "cite_guide"
        call = {"function": {"name": tool, "arguments": json.dumps({"id": ref})}}
        return httpx.Response(
            200,
            json={"choices": [{"message": {"tool_calls": [call]}}]},
            request=httpx.Request("POST", "https://example.invalid"),
        )

    monkeypatch.setattr(toolbox.httpx, "post", reply)
    s = message(client, "投影仪黑屏 型号=AA 会议室=301")
    assert status in s["trace"] and s["phase"] == "guide"
    assert not s.get("draft")
    if ref == "NONE":
        assert not s["sources"]
    else:
        assert s["sources"][0]["id"] == "AV-01"


def test_mcp_process():
    async def probe():
        spec = StdioServerParameters(
            command=sys.executable,
            args=[str(Path(__file__).resolve().parents[1] / "desk_mcp.py")],
            env={"PYTHONUTF8": "1"},
        )
        async with stdio_client(spec) as streams, ClientSession(*streams) as mcp:
            await mcp.initialize()
            assert {t.name for t in (await mcp.list_tools()).tools} == {
                "search_guides",
                "read_guide",
            }
            r = await mcp.call_tool("search_guides", {"query": "打印机卡纸"})
            assert not r.isError and "PR-01" in r.content[0].text
            r = await mcp.call_tool("read_guide", {"doc_id": "AV-01"})
            assert not r.isError and "HDMI" in r.content[0].text

    asyncio.run(asyncio.wait_for(probe(), timeout=45))
