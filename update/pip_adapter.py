"""Update yt-dlp with pip in the running interpreter.

Layer: adapter (pip subprocess). Exports: pip_update_ytdlp(), PIP_SPEC.
pip_update_ytdlp() runs `python -m pip install -U yt-dlp[default]` (includes yt-dlp-ejs)
and returns (ok, last 5 output lines); it never raises.
Easy to break: the new version is loaded only by a new process (see update/restart.py),
or when the entry point runs this before importing yt_dlp.
"""

import subprocess
import sys

PIP_SPEC = "yt-dlp[default]"


def pip_update_ytdlp(timeout: float = 300) -> tuple:
    cmd = [sys.executable, "-m", "pip", "install", "-U", "--disable-pip-version-check", PIP_SPEC]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        out = (r.stdout + r.stderr).strip().splitlines()
        return r.returncode == 0, "\n".join(out[-5:])
    except Exception as e:  # noqa: BLE001
        return False, str(e)
