import json
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from agentic_repair import cli
from agentic_repair.edits import EditError
from agentic_repair.publish import GitHub, open_pr

SHA = "a" * 40


def result(**kw):
    base = {"status": "fixed", "root_cause": "ping @someone", "explanation": "e", "risk": "low", "concerns": "",
            "attempts": 1, "log": "boom", "files": [{"path": "calc.py", "content": "x\n", "mode": "100644"}]}
    return {**base, **kw}


class FakeGitHub:
    def __init__(self, fail_on=None):
        self.calls, self.prs, self.branch, self.fail_on = [], [], False, fail_on
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def handle_any(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or "null")
                path = self.path.replace("/repos/o/r", "")
                outer.calls.append((self.command, path, body))
                status, reply = outer.reply(self.command, path, body)
                data = json.dumps(reply).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            do_GET = do_POST = do_PATCH = handle_any

            def log_message(self, *args):
                pass
        self.server = HTTPServer(("127.0.0.1", 0), Handler)

    def reply(self, method, path, body):
        if self.fail_on and path.startswith(self.fail_on):
            return 403, {"message": "forbidden"}
        if path.startswith("/pulls"):
            if method == "GET":
                return 200, self.prs
            self.prs.append({"html_url": "https://github.com/o/r/pull/1"})
            return 201, self.prs[0]
        if path == "/git/refs":
            if self.branch:
                return 422, {"message": "Reference already exists"}
            self.branch = True
        return 200, {"sha": "b" * 40, "tree": {"sha": "c" * 40}}


def test_opens_one_pr_even_when_run_twice(serve):
    fake = FakeGitHub()
    gh = GitHub("t", "o/r", serve(fake.server))
    assert open_pr(gh, result(), SHA, "dev", "pytest") == open_pr(gh, result(), SHA, "dev", "pytest")
    created = [c for c in fake.calls if c[:2] == ("POST", "/pulls")]
    assert len(created) == 1
    assert created[0][2]["base"] == "dev" and created[0][2]["head"].startswith("agentic-repair/")
    assert "@someone" not in created[0][2]["body"]
    assert not any("heads/dev" in json.dumps(c) for c in fake.calls), "must never push to the target branch"


def test_leftover_branch_is_reused(serve):
    fake = FakeGitHub()
    fake.branch = True
    assert open_pr(GitHub("t", "o/r", serve(fake.server)), result(), SHA, "dev", "pytest").endswith("/pull/1")


@pytest.mark.parametrize("bad", [
    {"path": ".github/workflows/x.yml", "content": "x", "mode": "100644"},
    {"path": "tests/test_x.py", "content": "x", "mode": "100644"},
    {"path": "link", "content": "/etc/passwd", "mode": "120000"}])
def test_tampered_result_is_refused_before_any_api_call(bad):
    with pytest.raises(EditError):
        open_pr(GitHub("t", "o/r", "http://127.0.0.1:9"), result(files=[bad]), SHA, "dev", "pytest")


def test_repair_branches_are_not_repaired():
    with pytest.raises(ValueError, match="repair branch"):
        open_pr(GitHub("t", "o/r"), result(), SHA, "agentic-repair/abc", "pytest")


def test_failed_publish_is_reported_as_a_failure(serve, tmp_path, monkeypatch, capsys):
    path = tmp_path / "r.json"
    path.write_text(json.dumps(result()))
    for k, v in {"GITHUB_REPOSITORY": "o/r", "AGENTIC_SHA": SHA, "AGENTIC_BRANCH": "dev", "AGENTIC_GITHUB_TOKEN": "hunter2",
                 "AGENTIC_TEST_COMMAND": "pytest", "GITHUB_API_URL": serve(FakeGitHub("/git/trees").server),
                 "GITHUB_STEP_SUMMARY": str(tmp_path / "summary")}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("AGENTIC_DASHBOARD_URL", raising=False)
    assert cli.main(["publish", str(path)]) == 1
    assert "publish failed" in (tmp_path / "summary").read_text()
    captured = capsys.readouterr()
    assert "403" in captured.err and "hunter2" not in captured.out + captured.err
