"""Run the project's own commands, without handing them our credentials."""
import os
import re
import signal
import subprocess
import tempfile
from dataclasses import dataclass

# INPUT_/AGENTIC_: our settings, including the LLM key. ACTIONS_*: runner tokens.
# GITHUB_ENV and friends: files that would let the command alter later CI steps.
_BLOCKED = re.compile(
    r"^(INPUT_.*|AGENTIC_.*|ACTIONS_.*|GITHUB_TOKEN|GH_TOKEN"
    r"|GITHUB_(ENV|PATH|OUTPUT|STATE|STEP_SUMMARY))$", re.I)
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
MAX_OUTPUT = 200_000


@dataclass
class Result:
    ok: bool
    output: str
    timed_out: bool = False


def clean_env():
    env = {k: v for k, v in os.environ.items() if not _BLOCKED.match(k)}
    # A same-second, same-size edit can otherwise be masked by a stale .pyc.
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def run(command, cwd, timeout):
    posix = os.name == "posix"
    args = ["bash", "-eo", "pipefail", "-c", command] if posix else command
    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen(
            args, cwd=cwd, env=clean_env(), stdin=subprocess.DEVNULL, stdout=log,
            stderr=subprocess.STDOUT, shell=not posix, start_new_session=posix)
        timed_out = False
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
        _kill_tree(proc)
        size = log.seek(0, os.SEEK_END)
        log.seek(max(0, size - MAX_OUTPUT))
        output = _ANSI.sub("", log.read().decode("utf-8", "replace")).replace("\r\n", "\n")
    if timed_out:
        output += f"\n[command timed out after {timeout}s]"
    return Result(proc.returncode == 0 and not timed_out, output, timed_out)


def _kill_tree(proc):
    """Stop the command and anything it left running in the background."""
    if os.name == "posix":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    elif proc.poll() is None:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    proc.wait()
