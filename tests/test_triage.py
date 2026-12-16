import hashlib
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

import ticket_data
import triage
from app import make_app


def test_digest_and_join_by_id(tmp_path, monkeypatch):
    for name, content in [
        ("X_train.csv", 'id,text\n2,"abc, xyz"\n1,def\n'),
        ("y_train.csv", "id,category_truth\n1,first\n2,second\n"),
    ]:
        (tmp_path / name).write_bytes(content.encode())
        monkeypatch.setitem(
            ticket_data.SHA256, name, hashlib.sha256(content.encode()).hexdigest()
        )
    assert ticket_data.load(tmp_path, "train") == [
        ("2", "abc, xyz", "second"),
        ("1", "def", "first"),
    ]
    (tmp_path / "X_train.csv").write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256"):
        ticket_data.load(tmp_path, "train")


def test_reject_unmatched_ids(tmp_path, monkeypatch):
    monkeypatch.setattr(ticket_data, "column", lambda path, name, key: {key: "test"})
    with pytest.raises(ValueError, match="Unmatched"):
        ticket_data.load(tmp_path, "test")


def test_threshold_or_review():
    p = {"first": "one", "second": "two", "margin": 0.13}
    assert triage.choose_threshold([p] * 49, ["one"] * 49) is None
    assert triage.choose_threshold([p] * 50, ["two"] * 50) is None
    assert triage.choose_threshold([p] * 50, ["one"] * 50) == 0.05
    assert triage.decision(p, None)["queue"] is None
    assert triage.decision(p, 0.15)["status"] == "review"
    assert triage.decision(p, 0.1)["queue"] == "one"


def test_disabled(tmp_path, monkeypatch):
    monkeypatch.delenv("DESK_TICKETS_DIR", raising=False)
    with TestClient(make_app(tmp_path / "disabled.db")) as api:
        assert api.post("/triage", json={"text": "sample"}).status_code == 503


def test_local_only_route(tmp_path, monkeypatch):
    rows = [
        (str(i), f"{label} {label} {i}", label)
        for i in range(30)
        for label in ("printer", "network", "mail")
    ]

    def training_only(path, split):
        assert split == "train"
        return rows

    monkeypatch.setattr(triage, "load", training_only)
    monkeypatch.setenv("DESK_TICKETS_DIR", str(tmp_path))
    db = tmp_path / "router.db"
    with TestClient(make_app(db)) as api:
        for text in ("  ", "x" * 2001):
            assert api.post("/triage", json={"text": text}).status_code == 422
        assert (
            api.post("/triage", json={"text": "printer"}).json()["queue"] == "printer"
        )
        assert api.post("/triage", json={"text": "未见词汇"}).json() == {
            "status": "review",
            "queue": None,
            "margin": None,
            "alternatives": [],
        }
    with closing(sqlite3.connect(db)) as c:
        for table in ("sessions", "tickets"):
            assert c.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (0,)
