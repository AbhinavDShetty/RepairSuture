"""Optional read-only dashboard. Stores signed reports sent by the workflow.

It holds no GitHub or LLM credentials and can't change any repository.
"""
import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field, ValidationError

MAX_BODY = 2_000_000
COLUMNS = ["repo", "sha", "branch", "status", "pr_url", "root_cause", "explanation", "diff", "risk", "concerns", "log"]


class Report(BaseModel):
    repo: str = Field(pattern=r"^[\w.-]+/[\w.-]+$", max_length=200)
    sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    branch: str = Field(max_length=300)
    status: Literal["pr_opened", "publish_failed", "no_fix", "not_reproduced"]
    pr_url: str = Field(default="", pattern=r"^(https://[^\s\"'<>]+)?$", max_length=500)
    root_cause: str = ""
    explanation: str = ""
    diff: str = ""
    risk: str = ""
    concerns: str = ""
    log: str = ""


def create_app(password, secret, db_path):
    if len(password) < 12 or len(secret) < 32:
        raise RuntimeError("Set DASHBOARD_PASSWORD (12+ characters) and DASHBOARD_SECRET (32+ characters).")
    app = FastAPI(title="Agentic CI Repair", docs_url=None, redoc_url=None, openapi_url=None)
    basic = HTTPBasic()

    def connect():
        db = sqlite3.connect(db_path)
        db.row_factory = sqlite3.Row
        return closing(db)

    with connect() as db, db:
        db.execute(f"CREATE TABLE IF NOT EXISTS reports (id INTEGER PRIMARY KEY, {', '.join(c + ' TEXT' for c in COLUMNS)},"
                   " received_at INTEGER, UNIQUE (repo, sha))")

    def login(credentials: HTTPBasicCredentials = Depends(basic)):
        if not secrets.compare_digest(credentials.password.encode(), password.encode()):
            raise HTTPException(401, "Wrong password", headers={"WWW-Authenticate": "Basic"})

    def save(report):
        values = [getattr(report, c) for c in COLUMNS] + [int(time.time())]
        names = COLUMNS + ["received_at"]
        with connect() as db, db:
            db.execute(f"INSERT INTO reports ({', '.join(names)}) VALUES ({', '.join('?' * len(names))}) "
                       f"ON CONFLICT (repo, sha) DO UPDATE SET {', '.join(f'{n} = excluded.{n}' for n in names)}", values)

    @app.get("/", dependencies=[Depends(login)])
    def index():
        return FileResponse(Path(__file__).with_name("index.html"))

    @app.get("/api/reports", dependencies=[Depends(login)])
    def reports():
        with connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM reports ORDER BY received_at DESC, id DESC LIMIT 100")]

    @app.get("/healthz")
    def health():
        return {"ok": True}

    @app.post("/api/reports", status_code=204)
    async def receive(request: Request):
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_BODY:
                raise HTTPException(413, "Report too large")
        timestamp = request.headers.get("x-agentic-timestamp", "")
        signature = request.headers.get("x-agentic-signature", "")
        expected = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected.encode(), signature.encode()):
            raise HTTPException(401, "Bad signature")
        if abs(time.time() - int(timestamp)) > 300:
            raise HTTPException(401, "Report expired")
        try:
            report = Report.model_validate_json(body)
        except ValidationError:
            raise HTTPException(422, "Invalid report") from None
        await run_in_threadpool(save, report)

    return app


def from_env():
    return create_app(os.environ.get("DASHBOARD_PASSWORD", ""), os.environ.get("DASHBOARD_SECRET", ""),
                      os.environ.get("DASHBOARD_DB", "dashboard.db"))
