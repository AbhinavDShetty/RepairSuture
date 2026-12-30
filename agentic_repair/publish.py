"""Open the pull request and send the optional dashboard report.

This runs in a separate job that holds the write token. It treats the fix as
untrusted input, never executes repository code, and only uses the GitHub API.
"""
import hashlib
import hmac
import json
import re
import time
import urllib.error
import urllib.request
from urllib.parse import quote, urlsplit

from . import edits

BRANCH_PREFIX = "agentic-repair/"


class GitHubError(RuntimeError):
    def __init__(self, status, message):
        super().__init__(f"GitHub API error {status}: {message}")
        self.status = status


class GitHub:
    def __init__(self, token, repo, api="https://api.github.com"):
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
            raise ValueError(f"bad repository name: {repo!r}")
        self.token, self.base = token, f"{api}/repos/{repo}"

    def call(self, method, path, body=None):
        request = urllib.request.Request(
            self.base + path, json.dumps(body).encode() if body is not None else None, method=method, headers={
                "Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
                "Content-Type": "application/json", "User-Agent": "agentic-repair"})
        try:
            with urllib.request.urlopen(request, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            raise GitHubError(e.code, e.read(800).decode("utf-8", "replace")) from None


def validate(result, allow_test_edits):
    files = result.get("files")
    if not isinstance(files, list) or not 0 < len(files) <= edits.MAX_FILES:
        raise edits.EditError("the fix has no files, or too many")
    for f in files:
        edits.check_path(f["path"], allow_test_edits)
        if f["mode"] not in ("100644", "100755"):
            raise edits.EditError("unsupported file mode")
        if not isinstance(f["content"], str) or len(f["content"].encode()) > edits.MAX_FILE_BYTES:
            raise edits.EditError(f"{f['path']} is too large")
    return files


def _quote(text, limit=3000):
    """Model text as a blockquote; '@' is defused so it can't notify people."""
    text = str(text)[:limit].replace("@", "@\u200b").replace("<", "&lt;")
    return "\n".join("> " + line for line in text.splitlines()) or "> (none)"


def pr_body(result, sha, command):
    fence = "`" * 6
    log = result.get("log", "")[-4000:].replace("`" * 3, "'''")
    return f"""An automated fix for the CI failure on {sha}. **Please review it before merging.**

**Root cause**
{_quote(result.get("root_cause", ""))}

**What changed**
{_quote(result.get("explanation", ""))}

**Verification:** the command below failed before this change and passed after it (attempt {int(result.get("attempts", 0))}).

{fence}
{command.replace("`" * 3, "'''")}
{fence}

**AI review (advisory):** {_quote(result.get("risk", ""), 20)[2:]} risk
{_quote(result.get("concerns", ""))}

<details><summary>Original failure output</summary>

{fence}
{log}
{fence}
</details>
"""


def open_pr(gh, result, sha, base_branch, command, allow_test_edits=False):
    """Create the branch and PR. Returns its URL. Safe to run twice for one commit."""
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("expected a full commit SHA")
    if base_branch.startswith(BRANCH_PREFIX):
        raise ValueError("refusing to repair a repair branch")
    files = validate(result, allow_test_edits)
    branch = BRANCH_PREFIX + sha[:12]
    owner = gh.base.split("/repos/")[1].split("/")[0]
    existing = gh.call("GET", f"/pulls?state=all&head={quote(f'{owner}:{branch}', safe='')}")
    if existing:
        return existing[0]["html_url"]

    parent = gh.call("GET", f"/git/commits/{sha}")
    tree = gh.call("POST", "/git/trees", {"base_tree": parent["tree"]["sha"], "tree": [
        {"path": f["path"], "mode": f["mode"], "type": "blob", "content": f["content"]} for f in files]})
    title = f"Fix CI failure on {base_branch} ({sha[:7]})"
    commit = gh.call("POST", "/git/commits", {"message": title, "tree": tree["sha"], "parents": [sha]})
    try:
        gh.call("POST", "/git/refs", {"ref": f"refs/heads/{branch}", "sha": commit["sha"]})
    except GitHubError as e:
        if e.status != 422:
            raise
        # Left over from a run that stopped before opening the PR.
        gh.call("PATCH", f"/git/refs/heads/{branch}", {"sha": commit["sha"], "force": True})
    pr = gh.call("POST", "/pulls", {
        "title": title, "head": branch, "base": base_branch, "body": pr_body(result, sha, command)})
    return pr["html_url"]


def sign(secret, timestamp, body):
    return hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()


def send_report(url, secret, report):
    if urlsplit(url).scheme != "https" and urlsplit(url).hostname not in ("localhost", "127.0.0.1"):
        raise ValueError("dashboard-url must use https")
    body, timestamp = json.dumps(report).encode(), str(int(time.time()))
    request = urllib.request.Request(url.rstrip("/") + "/api/reports", body, method="POST", headers={
        "Content-Type": "application/json", "User-Agent": "agentic-repair", "X-Agentic-Timestamp": timestamp,
        "X-Agentic-Signature": sign(secret, timestamp, body)})
    with urllib.request.urlopen(request, timeout=20):
        pass
