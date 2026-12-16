"""Run local planner scenarios against the API with an isolated SQLite database."""

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient


def evaluate():
    with (
        TemporaryDirectory() as tmp,
        patch.dict(
            os.environ,
            {
                "DESK_DB": str(Path(tmp) / "sandbox.db"),
                "DESK_PLANNER": "1",
                "DESK_LLM": "0",
                "DESK_BGE_DIR": "",
                "DESK_TICKETS_DIR": "",
                "DESK_INCIDENTS_FILE": str(
                    Path(__file__).with_name("incidents.demo.json")
                ),
            },
        ),
    ):
        from app import app
        from planner import KB

        records = []

        def record(name, state):
            records.append(
                {
                    "case": name,
                    "phase": state["phase"],
                    "trace": state["trace"],
                    "sources": [s["id"] for s in state.get("sources", [])],
                    "reply": state["reply"],
                }
            )

        with TestClient(app) as client:

            def send(text, previous=None):
                body = {"text": text}
                if previous:
                    body.update(
                        session=previous["session"], version=previous["version"]
                    )
                response = client.post("/chat", json=body)
                response.raise_for_status()
                return response.json()

            batch = client.post(
                "/team", json={"text": "办公网断网 位置=东楼；办公网断网 位置=西楼"}
            )
            batch.raise_for_status()
            a, b = [item["state"] for item in batch.json()["items"]]
            record("active_incident", a)
            record("expired_incident", b)
            if "incident_match" not in a["trace"] or b["sources"][0]["id"] != "NET-01":
                raise RuntimeError("Incident scopes changed")
            record("explicit_escalation", send("转人工", a))
            first = send("投影仪黑屏 会议室=A 型号=PX8")
            record("uncertain_connection", first)
            second = send("无线投屏", first)
            record("wireless_selected", second)
            record("avoid_repeat", send("补查其他方案", second))
            original = KB.lookup

            def unavailable(text, topic=None, **kwargs):
                if topic and "外接屏" in text:
                    raise RuntimeError("simulated retrieval failure")
                return original(text, topic, **kwargs)

            with patch.object(KB, "lookup", unavailable):
                recovered = send("投影仪有线连接外接屏黑屏 会议室=A 型号=PX8")
                record("retry_with_approved_terms", recovered)
            if (
                "refine" not in recovered["trace"]
                or recovered["sources"][0]["id"] != "AV-01"
            ):
                raise RuntimeError("Recovery did not reach the expected source")
        with closing(sqlite3.connect(os.environ["DESK_DB"])) as c:
            count = c.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
            if count:
                raise RuntimeError("Unconfirmed ticket created")
        return {
            "mode": "offline synthetic scenarios",
            "tickets_created": count,
            "records": records,
        }


if __name__ == "__main__":
    report = evaluate()
    Path("plan-results.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    for row in report["records"]:
        print(row["case"], row["phase"], row["trace"])
