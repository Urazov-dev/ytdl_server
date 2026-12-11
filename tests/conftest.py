"""Test setup: import ytdl_server with every path redirected to a temp dir.

Env vars are assigned (not setdefault) before import, so they win over ytdl.env.
YTDL_ENV_FILE points at a non-existent file so the real ytdl.env is never read.
"""

import os
import sys
import tempfile
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
if str(REPO_DIR) not in sys.path:
    sys.path.insert(0, str(REPO_DIR))

_TMP = Path(tempfile.mkdtemp(prefix="ytdl-tests-"))
os.environ["YTDL_ENV_FILE"] = str(_TMP / "no-such-ytdl.env")
os.environ["UPDATE_ON_START"] = "0"
os.environ["DOWNLOAD_DIR"] = str(_TMP / "storage")
os.environ["FALLBACK_DIR"] = str(_TMP / "downloads")
os.environ["LOG_FILE"] = str(_TMP / "test.log")
os.environ["WHISPER_URL"] = ""  # keep "Распознать" disabled in the page
