"""Choose which source files the agents get to see."""
import ast
import fnmatch
import os
import re
import subprocess

from .edits import read_text

MAX_TOTAL = 60_000
MAX_FILE = 16_000
WINDOW = 60
_PATH = re.compile(r"[\w.\-/\\]+\.(?:py|toml|cfg|ini|txt|json|ya?ml)\b")
_LINE = r'(?:", line |:)(\d+)'
_DEPENDENCY = re.compile(r"ModuleNotFoundError|No module named|No matching distribution|ResolutionImpossible|pip")
_DEP_FILES = ["requirements*.txt", "requirements/*.txt", "pyproject.toml", "setup.py", "setup.cfg"]
_SECRET = [".env*", "*/.env*", "*secret*", "*credential*", "*.pem", "*.key"]


def _git(root, *args):
    r = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.stdout if r.returncode == 0 else ""


def tracked_files(root):
    files = _git(root, "ls-files", "-z").split("\0")
    return [f for f in files if f and not any(fnmatch.fnmatch(f.lower(), p) for p in _SECRET)]


def _mentioned(output, files):
    """Files named in the output, latest mention first (usually nearest the error)."""
    by_name = {}
    for f in files:
        by_name.setdefault(os.path.basename(f), []).append(f)
    found = []
    for raw in reversed(_PATH.findall(output)):
        raw = raw.replace("\\", "/")
        raw = raw[2:] if raw.startswith("./") else raw
        if "site-packages/" in raw:
            continue
        hits = [f for f in by_name.get(os.path.basename(raw), []) if raw == f or raw.endswith("/" + f) or f.endswith("/" + raw)]
        if hits:
            found.append(max(hits, key=len))
    return found


def _imports(root, path, files):
    """Repo files that a Python file imports directly."""
    try:
        tree = ast.parse(read_text(os.path.join(root, path)))
    except (SyntaxError, ValueError, OSError):
        return []
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            names += [base] + [f"{base}.{a.name}".strip(".") for a in node.names]
    found = []
    for name in filter(None, names):
        tail = name.replace(".", "/")
        for candidate in (tail + ".py", tail + "/__init__.py"):
            found += [f for f in files if f == candidate or f.endswith("/" + candidate)]
    return found


def _excerpt(text, path, output):
    if len(text) <= MAX_FILE:
        return text, False
    lines = text.split("\n")
    pattern = re.compile(re.escape(os.path.basename(path)) + _LINE)
    centres = [int(n) for n in pattern.findall(output)][-5:] or [1]
    keep = sorted({i for c in centres for i in range(max(1, c - WINDOW), min(len(lines), c + WINDOW) + 1)})
    parts, previous = [], 0
    for i in keep:
        if i != previous + 1:
            parts.append(f"[... lines {previous + 1}-{i - 1} omitted ...]")
        parts.append(lines[i - 1])
        previous = i
    return "\n".join(parts)[:MAX_FILE], True


def gather(root, output):
    """Build the repository part of the prompt."""
    files = tracked_files(root)
    changed = [f for f in _git(root, "show", "--name-only", "--format=", "-z", "HEAD").split("\0") if f in files]
    primary = _mentioned(output, files)
    if _DEPENDENCY.search(output):
        primary += [f for f in files if any(fnmatch.fnmatch(f, p) for p in _DEP_FILES)]
    primary = list(dict.fromkeys(primary + changed))
    imported = [i for f in primary if f.endswith(".py") for i in _imports(root, f, files)]

    sections, used = [], 0
    for path in dict.fromkeys(primary + imported):
        full = os.path.join(root, path)
        if os.path.islink(full):
            continue
        try:
            body, partial = _excerpt(read_text(full), path, output)
        except (OSError, UnicodeDecodeError):
            continue
        if used + len(body) > MAX_TOTAL:
            continue
        used += len(body)
        note = " (excerpt)" if partial else ""
        sections.append(f"=== FILE {path}{note} ===\n{body}\n=== END {path} ===")

    listing = "\n".join(files[:300])
    last_diff = _git(root, "show", "--format=", "HEAD")[:8000] if changed else ""
    return (f"Files in the repository:\n{listing}\n\nLatest commit's diff:\n{last_diff or '(none)'}\n\n"
            + "\n\n".join(sections))
