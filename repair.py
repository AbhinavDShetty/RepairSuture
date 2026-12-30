#!/usr/bin/env python3
"""Entry point. Run with `python3 -I repair.py ...`.

-I keeps the current directory (the untrusted target repo) off sys.path, so a
file such as json.py in that repo can't be imported in place of the real one.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agentic_repair.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
