import json
import time

import pytest
from fastapi.testclient import TestClient

from agentic_repair.publish import sign
from app import create_app

SECRET, PASSWORD = "s" * 32, "p" * 12


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(PASSWORD, SECRET, str(tmp_path / "d.db")))


def send(client, secret=SECRET, age=0, **kw):
    report = {"repo": "o/r", "sha": "a" * 40, "branch": "main", "status": "no_fix", **kw}
    body, stamp = json.dumps(report).encode(), str(int(time.time()) - age)
    return client.post("/api/reports", content=body, headers={
        "X-Agentic-Timestamp": stamp, "X-Agentic-Signature": sign(secret, stamp, body)}).status_code


def test_login_is_required(client):
    assert client.get("/").status_code == client.get("/api/reports").status_code == 401
    assert client.get("/", auth=("x", "wrong")).status_code == 401
    assert client.get("/", auth=("x", PASSWORD)).status_code == 200


def test_reports_need_a_fresh_valid_signature(client):
    assert client.post("/api/reports", content=b"{}").status_code == 401
    assert send(client, secret="wrong") == 401
    assert send(client, age=900) == 401
    assert send(client, pr_url="javascript:alert(1)") == 422
    assert send(client) == 204


def test_a_rerun_updates_its_report(client):
    send(client)
    send(client, status="pr_opened", pr_url="https://github.com/o/r/pull/1")
    rows = client.get("/api/reports", auth=("x", PASSWORD)).json()
    assert [r["status"] for r in rows] == ["pr_opened"]


def test_weak_settings_are_refused(tmp_path):
    with pytest.raises(RuntimeError):
        create_app("", "", str(tmp_path / "d.db"))
