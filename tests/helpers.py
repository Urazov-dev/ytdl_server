"""Shared test helpers (not fixtures): layer checks run in a fresh interpreter."""

import subprocess
import sys
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent


def assert_not_imported(module: str, banned: str) -> None:
    """Importing `module` must not load `banned` or any of its submodules (layer rule)."""
    code = (
        f"import sys, {module}; "
        f"bad = [m for m in sys.modules if m == {banned!r} or m.startswith({banned!r} + '.')]; "
        "print(bad); sys.exit(1 if bad else 0)"
    )
    r = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60, cwd=str(REPO_DIR), check=False
    )
    assert r.returncode == 0, r.stdout + r.stderr
