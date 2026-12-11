"""pip adapter (update/pip_adapter.py): output trimming, failures and timeout; subprocess is faked."""

import subprocess
import sys

from update import pip_adapter


class _Done:
    def __init__(self, rc, stdout="", stderr=""):
        self.returncode = rc
        self.stdout = stdout
        self.stderr = stderr


def test_pip_success_returns_last_five_lines(monkeypatch):
    seen = {}

    def fake_run(cmd, capture_output, text, timeout, check):
        seen["cmd"], seen["timeout"], seen["check"] = cmd, timeout, check
        out = "\n".join(f"line {i}" for i in range(10))
        return _Done(0, stdout=out, stderr="")

    monkeypatch.setattr(pip_adapter.subprocess, "run", fake_run)
    ok, txt = pip_adapter.pip_update_ytdlp()
    assert ok is True
    assert txt == "\n".join(f"line {i}" for i in range(5, 10))
    assert seen["cmd"][:3] == [sys.executable, "-m", "pip"]
    assert seen["cmd"][-1] == "yt-dlp[default]"
    assert seen["timeout"] == 300
    assert seen["check"] is False  # a pip failure is reported as (False, text), never raised


def test_pip_nonzero_exit_is_not_ok_and_merges_stdout_and_stderr(monkeypatch):
    monkeypatch.setattr(
        pip_adapter.subprocess, "run", lambda *a, **k: _Done(1, stdout="resolving\n", stderr="ERROR: no network\r\n")
    )
    ok, txt = pip_adapter.pip_update_ytdlp()
    assert ok is False
    assert "ERROR: no network" in txt and "resolving" in txt


def test_pip_timeout_never_raises(monkeypatch):
    def boom(*a, **k):
        raise subprocess.TimeoutExpired(cmd="pip", timeout=300)

    monkeypatch.setattr(pip_adapter.subprocess, "run", boom)
    ok, txt = pip_adapter.pip_update_ytdlp()
    assert ok is False and "timed out" in txt
