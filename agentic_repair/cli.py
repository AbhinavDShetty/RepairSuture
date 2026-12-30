"""Command line: `fix` repairs a checkout, `publish` opens the PR."""
import argparse
import json
import os
import sys

from .llm import LLM, LLMError
from .pipeline import repair
from .publish import GitHub, open_pr, send_report

DEFAULT_URL = "https://ollama.com/v1"
DEFAULT_MODEL = "gpt-oss:120b"


def _env(name, default=""):
    return os.environ.get(name) or default


def _append(variable, text):
    if os.environ.get(variable):
        with open(os.environ[variable], "a", encoding="utf-8") as f:
            f.write(text + "\n")


def _command():
    parts = [_env("AGENTIC_INSTALL_COMMAND").strip(), _env("AGENTIC_TEST_COMMAND").strip()]
    return "\n".join(p for p in parts if p)


def fix(args):
    command = args.command or _command()
    if not command:
        raise ValueError("no test command given")
    if args.attempts < 1:
        raise ValueError("attempts must be at least 1")
    llm = LLM(args.base_url, args.model, _env("AGENTIC_LLM_API_KEY"))
    result = repair(os.path.abspath(args.repo), command, llm, args.attempts, args.timeout, args.allow_test_edits)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(result, f)
    print(f"\nResult: {result['status']}\nRoot cause: {result['root_cause'] or '-'}\n{result['explanation']}")
    if result["diff"]:
        print(f"Risk: {result['risk']}. {result['concerns']}\n\n{result['diff']}")
    _append("GITHUB_OUTPUT", f"status={result['status']}")
    return 0


def publish(args):
    with open(args.result, encoding="utf-8") as f:
        result = json.load(f)
    repo, sha, branch = _env("GITHUB_REPOSITORY"), _env("AGENTIC_SHA"), _env("AGENTIC_BRANCH")
    status, url, error = str(result.get("status")), "", None
    if status == "fixed":
        try:
            gh = GitHub(_env("AGENTIC_GITHUB_TOKEN"), repo, _env("GITHUB_API_URL", "https://api.github.com"))
            url = open_pr(gh, result, sha, branch, _command(), args.allow_test_edits)
            status = "pr_opened"
            print(f"Pull request: {url}")
        except (RuntimeError, ValueError, OSError) as e:
            status, error = "publish_failed", e
    _append("GITHUB_STEP_SUMMARY", f"### Agentic repair: {status.replace('_', ' ')}\n\n{url or 'No pull request.'}")
    if _env("AGENTIC_DASHBOARD_URL"):
        report = {k: result.get(k, "") for k in ("root_cause", "explanation", "diff", "risk", "concerns", "log")}
        report.update(repo=repo, sha=sha, branch=branch, status=status, pr_url=url)
        try:
            send_report(_env("AGENTIC_DASHBOARD_URL"), _env("AGENTIC_DASHBOARD_SECRET"), report)
        except (ValueError, OSError) as e:
            print(f"::warning::Dashboard report failed: {e}")
    if error:
        raise error
    return 0


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    parser = argparse.ArgumentParser(prog="agentic-repair", description=__doc__)
    commands = parser.add_subparsers(required=True)
    p = commands.add_parser("fix", help="diagnose a failing command and fix the checkout in place")
    p.add_argument("command", nargs="?", help="the failing command, e.g. 'pytest -q'")
    p.add_argument("--repo", default=".")
    p.add_argument("--output", help="write the result as JSON")
    p.add_argument("--attempts", type=int, default=int(_env("AGENTIC_ATTEMPTS", "3")))
    p.add_argument("--timeout", type=int, default=int(_env("AGENTIC_TIMEOUT", "900")), help="seconds per run")
    p.add_argument("--base-url", default=_env("AGENTIC_LLM_BASE_URL", DEFAULT_URL))
    p.add_argument("--model", default=_env("AGENTIC_LLM_MODEL", DEFAULT_MODEL))
    p.set_defaults(run=fix)
    q = commands.add_parser("publish", help="open a pull request from a result file (used by the workflow)")
    q.add_argument("result")
    q.set_defaults(run=publish)
    for s in (p, q):
        s.add_argument("--allow-test-edits", action="store_true", default=_env("AGENTIC_ALLOW_TEST_EDITS") == "true")
    args = parser.parse_args(argv)
    try:
        return args.run(args)
    except (LLMError, RuntimeError, ValueError, OSError) as e:
        print(f"::error::{e}" if os.environ.get("GITHUB_ACTIONS") else f"error: {e}", file=sys.stderr)
        return 1
