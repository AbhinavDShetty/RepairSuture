import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fake_llm import default_reply, serve as llm_server

from agentic_repair import context, runner
from agentic_repair.llm import LLM, LLMError, parse_json
from agentic_repair.pipeline import repair

ROOT = Path(__file__).resolve().parent.parent
CHECK = f'"{sys.executable}" check.py'


class Script:
    """LLM double: canned developer replies; records prompts."""

    def __init__(self, *replies, review='{"risk": "low", "concerns": "none"}'):
        self.replies, self.review, self.prompts = list(replies), review, []

    def chat(self, system, user):
        if "investigator" in system:
            return "cause"
        if "code reviewer" in system:
            return self.review
        self.prompts.append(user)
        return self.replies.pop(0)


def fix(replace, find="return a - b", path="calc.py"):
    return json.dumps({"explanation": "e", "edits": [{"path": path, "find": find, "replace": replace}]})


def test_fixes_after_a_failed_and_a_rejected_attempt(repo):
    llm = Script(fix("return a * b"), fix("x", path=".github/workflows/ci.yml"), fix("return a + b"))
    result = repair(repo, CHECK, llm)
    assert (result["status"], result["attempts"], result["risk"]) == ("fixed", 3, "low")
    assert [f["path"] for f in result["files"]] == ["calc.py"]
    assert "a * b" in llm.prompts[1] and "protected" in llm.prompts[2]
    assert "def add" in llm.prompts[0], "the developer must see the source"


def test_unfixed_repo_is_left_untouched(repo):
    before = (repo / "calc.py").read_bytes()
    result = repair(repo, CHECK, Script(fix("return 0"), fix("return 1")), attempts=2)
    assert result["status"] == "no_fix" and result["files"] == []
    assert (repo / "calc.py").read_bytes() == before


def test_passing_command_makes_no_llm_calls(repo):
    assert repair(repo, "exit 0", None)["status"] == "not_reproduced"


def test_model_can_decline(repo):
    assert repair(repo, CHECK, Script('{"explanation": "no", "edits": []}'))["status"] == "no_fix"


def test_unparseable_review_is_not_given_a_score(repo):
    assert repair(repo, CHECK, Script(fix("return a + b"), review="hm"))["risk"] == "not reviewed"


def test_commands_do_not_see_credentials(repo, monkeypatch):
    for name in ("AGENTIC_LLM_API_KEY", "GITHUB_TOKEN", "ACTIONS_RUNTIME_TOKEN", "GITHUB_ENV", "INPUT_KEY"):
        monkeypatch.setenv(name, "hunter2")
    out = runner.run(f'"{sys.executable}" -c "import os; print(ascii(dict(os.environ)))"', repo, 30)
    assert out.ok and "hunter2" not in out.output


def test_timeout_is_a_failure(repo):
    start = time.monotonic()
    result = runner.run(f'"{sys.executable}" -c "import time; time.sleep(30)"', repo, 1)
    assert not result.ok and result.timed_out and time.monotonic() - start < 15


def test_context_follows_imports_and_skips_secrets(repo):
    (repo / ".env").write_text("KEY=hunter2")
    subprocess.run(["git", "add", "-f", "."], cwd=repo, check=True)
    text = context.gather(repo, 'File "check.py", line 2\nAssertionError .env')
    assert "=== FILE calc.py" in text and "hunter2" not in text


def test_large_files_are_excerpted_around_the_error(repo):
    (repo / "calc.py").write_text("\n".join(f"line_{i} = {i}" for i in range(1, 5001)))
    text = context.gather(repo, 'File "calc.py", line 3000, in x')
    assert "line_3000 =" in text and "line_100 =" not in text and "(excerpt)" in text


@pytest.mark.parametrize("reply", ['{"a": 1}', '```json\n{"a": 1}\n```', 'Use {x}: {"a": 1} ok'])
def test_parse_json(reply):
    assert parse_json(reply) == {"a": 1}


def test_llm_requires_https():
    with pytest.raises(LLMError):
        LLM("http://example.com/v1", "m")


def test_cli_end_to_end_ignores_planted_modules(repo, serve, tmp_path):
    (repo / "json.py").write_text("raise SystemExit('planted module imported')")
    env = {**os.environ, "AGENTIC_LLM_BASE_URL": serve(llm_server(reply=default_reply)) + "/v1",
           "AGENTIC_TEST_COMMAND": CHECK, "GITHUB_OUTPUT": str(tmp_path / "out")}
    done = subprocess.run([sys.executable, "-I", str(ROOT / "repair.py"), "fix", "--output", str(tmp_path / "r.json")],
                          cwd=repo, env=env, capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stdout + done.stderr
    assert json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))["status"] == "fixed"
    assert (tmp_path / "out").read_text().strip() == "status=fixed"
    assert "a + b" in (repo / "calc.py").read_text()
