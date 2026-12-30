import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "tests", ROOT / "dashboard"):
    sys.path.insert(0, str(p))


@pytest.fixture
def repo(tmp_path):
    """A git repo whose calc.add() is wrong."""
    root = tmp_path / "repo"
    root.mkdir()
    (root / "calc.py").write_bytes(b"def add(a, b):\n    return a - b\n")
    (root / "check.py").write_bytes(b"import calc\nassert calc.add(1, 2) == 3\n")
    for args in (["init", "-q"], ["add", "."],
                 ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "init"]):
        subprocess.run(["git", *args], cwd=root, check=True)
    return root


@pytest.fixture
def serve():
    servers = []

    def start(server):
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_port}"
    yield start
    for s in servers:
        s.shutdown()
        s.server_close()
