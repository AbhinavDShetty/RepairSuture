#!/usr/bin/env python3
"""Measure the fix rate of a real model on small broken projects.

    AGENTIC_LLM_API_KEY=... python evals/run.py [--model NAME] [--base-url URL] [--runs N]

Each case has a visible check (what CI runs) and a hidden one, so a fix that
only games the visible check is counted as wrong. Generated code is executed
on this machine; use a container or VM if that matters to you.
"""
import argparse
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agentic_repair.cli import DEFAULT_MODEL, DEFAULT_URL  # noqa: E402
from agentic_repair.llm import LLM  # noqa: E402
from agentic_repair.pipeline import repair  # noqa: E402
from agentic_repair.runner import run  # noqa: E402

# name: (files, visible check, hidden check). hidden=None means the right answer is "no fix".
CASES = {
    "syntax_error": (
        {"app.py": "def greet(name):\n    return 'hi ' + name\n\nprint(greet('x')\n"},
        "import app", "import app; assert app.greet('bob') == 'hi bob'"),
    "wrong_operator": (
        {"cart.py": "def total(prices, discount):\n    return sum(prices) + discount\n"},
        "import cart; assert cart.total([10, 5], 3) == 12",
        "import cart; assert cart.total([1, 2, 3], 1) == 5"),
    "missing_import": (
        {"store.py": "def dump(value):\n    return json.dumps(value, sort_keys=True)\n"},
        "import store; assert store.dump({}) == '{}'",
        "import store; assert store.dump({'b': 1, 'a': 2}) == '{\"a\": 2, \"b\": 1}'"),
    "renamed_function": (
        {"util.py": "def slugify(text):\n    return text.lower().replace(' ', '-')\n",
         "blog.py": "from util import make_slug\n\ndef url(title):\n    return '/posts/' + make_slug(title)\n"},
        "import blog; assert blog.url('A B') == '/posts/a-b'",
        "import blog; assert blog.url('Hello Big World') == '/posts/hello-big-world'"),
    "off_by_one": (
        {"pages.py": "def pages(items, size):\n    return [items[i:i + size] for i in range(0, len(items) - 1, size)]\n"},
        "import pages; assert pages.pages([1, 2, 3], 2) == [[1, 2], [3]]",
        "import pages; assert pages.pages([1], 1) == [[1]]; assert pages.pages([], 2) == []"),
    "none_handling": (
        {"stats.py": "def mean(values):\n    return sum(values) / len(values)\n",
         "report.py": "from stats import mean\n\ndef line(values):\n    m = mean(values)\n"
                      "    return 'n/a' if m is None else f'{m:.1f}'\n"},
        "import report; assert report.line([]) == 'n/a'",
        "import report; assert report.line([1, 2]) == '1.5'; assert report.line([]) == 'n/a'"),
    "unfixable_outage": (
        {"deploy.py": "import os\n\ndef token():\n    return os.environ['DEPLOY_TOKEN_NOT_SET']\n"},
        "raise SystemExit('registry.example.com returned 503 Service Unavailable')", None),
}


def run_case(name, llm):
    files, visible, hidden = CASES[name]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root:
        for path, text in files.items():
            Path(root, path).write_text(text, encoding="utf-8", newline="\n")
        Path(root, "test_visible.py").write_text(visible + "\n", encoding="utf-8")
        for args in (["init", "-q"], ["add", "."],
                     ["-c", "user.name=eval", "-c", "user.email=eval@example.com", "commit", "-qm", "init"]):
            subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
        try:
            result = repair(root, f'"{sys.executable}" test_visible.py', llm, timeout=60, say=lambda *_: None)
        except RuntimeError as e:
            return "ERROR", str(e)
        if hidden is None:
            return ("PASS" if result["status"] == "no_fix" else "WRONG"), result["status"]
        if result["status"] != "fixed":
            return "MISS", result["explanation"]
        Path(root, "test_hidden.py").write_text(hidden + "\n", encoding="utf-8")
        ok = run(f'"{sys.executable}" test_hidden.py', root, 60).ok
        return ("PASS" if ok else "WRONG"), f"{result['attempts']} attempt(s), risk {result['risk']}"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--base-url", default=DEFAULT_URL)
    p.add_argument("--runs", type=int, default=1)
    args = p.parse_args()
    llm = LLM(args.base_url, args.model, os.environ.get("AGENTIC_LLM_API_KEY", ""))
    jobs = [name for name in CASES for _ in range(args.runs)]
    with ThreadPoolExecutor(4) as pool:
        outcomes = list(pool.map(lambda n: run_case(n, llm), jobs))
    for name, (verdict, detail) in zip(jobs, outcomes):
        print(f"{verdict:6} {name:18} {detail[:150]}")
    passed = sum(v == "PASS" for v, _ in outcomes)
    print(f"\n{args.model}: {passed}/{len(jobs)} correct, {sum(v == 'WRONG' for v, _ in outcomes)} wrong")
    return 0 if passed == len(jobs) else 1


if __name__ == "__main__":
    sys.exit(main())
