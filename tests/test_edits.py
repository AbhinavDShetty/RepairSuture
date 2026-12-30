import os

import pytest

from agentic_repair import edits
from agentic_repair.edits import EditError


def edit(path, find, replace):
    return {"path": path, "find": find, "replace": replace}


@pytest.mark.parametrize("path", [
    "../x.py", "/etc/passwd", "a/../../x", "./calc.py", "C:/x", "a\\b.py", ".git/config", "sub/.GIT/hooks/x",
    ".github/workflows/ci.yml", ".GitHub/workflows/ci.yml", "", None, "a\nb", "..", "tests/test_a.py",
    "pkg/test_a.py", "conftest.py", "pytest.ini"])
def test_forbidden_paths(path):
    with pytest.raises(EditError):
        edits.check_path(path)


def test_test_files_can_be_allowed_but_ci_config_cannot():
    assert edits.check_path("tests/test_a.py", True)
    with pytest.raises(EditError):
        edits.check_path(".github/workflows/ci.yml", True)


def test_one_bad_edit_rejects_everything(repo):
    before = (repo / "calc.py").read_bytes()
    with pytest.raises(EditError):
        edits.plan(repo, [edit("calc.py", "a - b", "a + b"), edit("calc.py", "missing", "x")])
    assert (repo / "calc.py").read_bytes() == before
    assert not list(repo.glob("*.rej"))


def test_ambiguous_find_is_rejected(repo):
    with pytest.raises(EditError, match="exactly once"):
        edits.plan(repo, [edit("calc.py", "a", "z")])


def test_apply_then_revert_including_new_file(repo):
    before = (repo / "calc.py").read_bytes()
    changes = edits.plan(repo, [edit("calc.py", "a - b", "a + b"), edit("pkg/new.py", "", "x = 1\n")])
    edits.write(repo, changes)
    assert b"a + b" in (repo / "calc.py").read_bytes() and (repo / "pkg/new.py").exists()
    edits.revert(repo, changes)
    assert (repo / "calc.py").read_bytes() == before and not (repo / "pkg/new.py").exists()


def test_crlf_is_preserved(repo):
    (repo / "calc.py").write_bytes(b"a = 1\r\nb = 2\r\n")
    changes = edits.plan(repo, [edit("calc.py", "a = 1\nb = 2", "a = 1\nb = 3")])
    assert changes[0].after == "a = 1\r\nb = 3\r\n"


def test_symlinks_are_refused(repo, tmp_path):
    try:
        os.symlink(tmp_path, repo / "link", target_is_directory=True)
    except OSError:
        pytest.skip("symlinks unavailable")
    with pytest.raises(EditError, match="symlink"):
        edits.plan(repo, [edit("link/evil.py", "", "x")])
