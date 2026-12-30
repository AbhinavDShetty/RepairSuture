"""Validate and apply the edits proposed by the model.

Edits are computed fully in memory first, so a bad edit rejects the whole
proposal and nothing is ever half-applied.
"""
import difflib
import fnmatch
import os
import posixpath
from dataclasses import dataclass
from typing import Optional

MAX_FILES = 10
MAX_FILE_BYTES = 500_000

# Never editable: these control CI itself or could hide the failure.
PROTECTED = [".git/*", ".github/*", ".gitlab-ci.yml", ".circleci/*", ".gitmodules", ".gitattributes"]
TEST_FILES = [
    "test/*", "*/test/*", "tests/*", "*/tests/*", "test_*.py", "*/test_*.py", "*_test.py",
    "conftest.py", "*/conftest.py", "pytest.ini", "*/pytest.ini", ".pytest.ini", "tox.ini", "*/tox.ini",
]


class EditError(ValueError):
    """The proposal is unusable. The message is fed back to the model."""


@dataclass
class Change:
    path: str
    before: Optional[str]  # None when the file is new
    after: str
    mode: str = "100644"


def check_path(path, allow_test_edits=False):
    """Return the path if it is a safe repo-relative one, else raise EditError."""
    if not isinstance(path, str) or not path or len(path) > 300:
        raise EditError("each edit needs a 'path'")
    bad_chars = any(c in path for c in '\\:') or any(ord(c) < 32 for c in path)
    if bad_chars or path.startswith("/") or posixpath.normpath(path) != path or path.split("/")[0] == "..":
        raise EditError(f"unsafe path: {path!r}")
    lowered = path.lower()
    if ".git" in lowered.split("/") or any(fnmatch.fnmatchcase(lowered, p) for p in PROTECTED):
        raise EditError(f"{path} is protected and must not be edited")
    if not allow_test_edits and any(fnmatch.fnmatchcase(lowered, p) for p in TEST_FILES):
        raise EditError(f"{path} is a test file; fix the code under test instead")
    return path


def _resolve(root, path):
    full = os.path.join(root, *path.split("/"))
    # Refuse symlinks anywhere on the path: they could point outside the repo.
    if os.path.realpath(full) != os.path.join(os.path.realpath(root), *path.split("/")):
        raise EditError(f"{path} goes through a symlink")
    return full


def read_text(full):
    with open(full, encoding="utf-8", newline="") as f:
        return f.read()


def plan(root, edits, allow_test_edits=False):
    """Turn model edits into a list of Changes without touching the disk."""
    if not isinstance(edits, list) or not edits:
        raise EditError("no edits were proposed")
    changes = {}
    for edit in edits:
        if not isinstance(edit, dict):
            raise EditError("each edit must be an object")
        path = check_path(edit.get("path"), allow_test_edits)
        find, replace = edit.get("find", ""), edit.get("replace")
        if not isinstance(find, str) or not isinstance(replace, str):
            raise EditError(f"{path}: 'find' and 'replace' must be strings")
        change = changes.get(path) or _load(root, path)
        if not find:
            if change.after:
                raise EditError(f"{path} already exists; 'find' must quote the text to replace")
            change.after = replace
        else:
            if "\r\n" in change.after:
                find, replace = (s.replace("\r\n", "\n").replace("\n", "\r\n") for s in (find, replace))
            count = change.after.count(find)
            if count != 1:
                raise EditError(f"{path}: 'find' text occurs {count} times, it must occur exactly once")
            change.after = change.after.replace(find, replace)
        if len(change.after.encode("utf-8")) > MAX_FILE_BYTES:
            raise EditError(f"{path} would be too large")
        changes[path] = change
    result = [c for c in changes.values() if c.after != (c.before or "") or c.before is None]
    if not result:
        raise EditError("the edits change nothing")
    if len(result) > MAX_FILES:
        raise EditError(f"too many files changed (limit {MAX_FILES})")
    return result


def _load(root, path):
    full = _resolve(root, path)
    if not os.path.lexists(full):
        return Change(path, None, "")
    if not os.path.isfile(full):
        raise EditError(f"{path} is not a file")
    try:
        text = read_text(full)
    except UnicodeDecodeError:
        raise EditError(f"{path} is not a UTF-8 text file") from None
    executable = os.name == "posix" and os.access(full, os.X_OK)
    return Change(path, text, text, "100755" if executable else "100644")


def write(root, changes):
    for c in changes:
        full = _resolve(root, c.path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8", newline="") as f:
            f.write(c.after)


def revert(root, changes):
    for c in changes:
        full = _resolve(root, c.path)
        if c.before is None:
            if os.path.exists(full):
                os.remove(full)
        else:
            with open(full, "w", encoding="utf-8", newline="") as f:
                f.write(c.before)


def diff(changes):
    out = []
    for c in changes:
        old = "/dev/null" if c.before is None else f"a/{c.path}"
        lines = difflib.unified_diff(
            (c.before or "").splitlines(), c.after.splitlines(), old, f"b/{c.path}", lineterm="")
        out.extend(lines)
    return "\n".join(out)
