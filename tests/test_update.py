"""yt-dlp update: UpdateService rules, the pip adapter (subprocess faked) and the restart helper (os/Popen faked)."""
import os
import subprocess
import sys
from download.presets import QUALITY
from types import SimpleNamespace

import pytest

import update.pip_adapter as pip_adapter
import update.restart as restart
from errors import Conflict, Failed
from jobs.service import JobService
from jobs.storage import Storage
from jobs.store import JobStore
from update.service import UpdateService


@pytest.fixture
def env(tmp_path):
    store = JobStore()
    jobs = JobService(store, Storage(tmp_path / "s", tmp_path / "f"), lambda job: None, keep_days=7, qualities=QUALITY)
    calls = SimpleNamespace(pip=0, restart=0, pip_result=(True, "Successfully installed yt-dlp"))

    def fake_pip():
        calls.pip += 1
        return calls.pip_result

    def fake_schedule():
        calls.restart += 1

    svc = UpdateService(jobs, fake_pip, fake_schedule)
    return SimpleNamespace(store=store, jobs=jobs, svc=svc, calls=calls)


def _add(env, status):
    env.store.add({"id": f"j-{status}", "status": status, "created": 1.0})


def test_update_refused_while_a_download_is_queued_or_running(env):
    _add(env, "queued")
    with pytest.raises(Conflict) as ei:
        env.svc.update()
    assert ei.value.status == 409
    assert env.calls.pip == 0 and env.calls.restart == 0


def test_update_ignores_finished_jobs_as_busy(env):
    _add(env, "done")
    _add(env, "error")
    _add(env, "cancelled")
    out = env.svc.update()
    assert out == {"ok": True, "output": "Successfully installed yt-dlp", "restarting": True}
    assert env.calls.pip == 1 and env.calls.restart == 1


def test_update_failure_is_500_with_last_300_chars_of_output(env):
    env.calls.pip_result = (False, "x" * 1000 + "END")
    with pytest.raises(Failed) as ei:
        env.svc.update()
    assert ei.value.status == 500
    assert ei.value.message == "Обновление не удалось: " + ("x" * 1000 + "END")[-300:]
    assert env.calls.restart == 0  # no restart after a failed update


def test_update_failure_with_empty_output_has_just_the_prefix(env):
    env.calls.pip_result = (False, "")
    with pytest.raises(Failed) as ei:
        env.svc.update()
    assert ei.value.message == "Обновление не удалось: "


def test_update_success_schedules_exactly_one_restart(env):
    env.svc.update()
    assert env.calls.restart == 1


# ---- pip adapter
class _Done:
    def __init__(self, rc, stdout="", stderr=""):
        self.returncode = rc
        self.stdout = stdout
        self.stderr = stderr


def test_pip_success_returns_last_five_lines(monkeypatch):
    seen = {}

    def fake_run(cmd, capture_output, text, timeout):
        seen["cmd"], seen["timeout"] = cmd, timeout
        out = "\n".join(f"line {i}" for i in range(10))
        return _Done(0, stdout=out, stderr="")

    monkeypatch.setattr(pip_adapter.subprocess, "run", fake_run)
    ok, txt = pip_adapter.pip_update_ytdlp()
    assert ok is True
    assert txt == "\n".join(f"line {i}" for i in range(5, 10))
    assert seen["cmd"][:3] == [sys.executable, "-m", "pip"]
    assert seen["cmd"][-1] == "yt-dlp[default]"
    assert seen["timeout"] == 300


def test_pip_nonzero_exit_is_not_ok_and_merges_stdout_and_stderr(monkeypatch):
    monkeypatch.setattr(pip_adapter.subprocess, "run",
                        lambda *a, **k: _Done(1, stdout="resolving\n", stderr="ERROR: no network\r\n"))
    ok, txt = pip_adapter.pip_update_ytdlp()
    assert ok is False
    assert "ERROR: no network" in txt and "resolving" in txt


def test_pip_timeout_never_raises(monkeypatch):
    def boom(*a, **k):
        raise subprocess.TimeoutExpired(cmd="pip", timeout=300)

    monkeypatch.setattr(pip_adapter.subprocess, "run", boom)
    ok, txt = pip_adapter.pip_update_ytdlp()
    assert ok is False and "timed out" in txt


def test_pip_empty_output_on_success_is_ok_with_empty_text(monkeypatch):
    monkeypatch.setattr(pip_adapter.subprocess, "run", lambda *a, **k: _Done(0))
    assert pip_adapter.pip_update_ytdlp() == (True, "")


# ---- restart helper
class _Exit(Exception):
    pass


def _raise_exit(code):
    raise _Exit(code)


def test_restart_starts_detached_copy_with_update_off_and_exits(monkeypatch, tmp_path):
    slept, popen_calls = [], []
    monkeypatch.setattr(restart.time, "sleep", lambda s: slept.append(s))
    monkeypatch.setattr(restart.subprocess, "Popen", lambda *a, **k: popen_calls.append((a, k)))

    monkeypatch.setattr(restart.os, "_exit", _raise_exit)
    script = tmp_path / "ytdl_server.py"
    with pytest.raises(_Exit) as ei:
        restart.restart_process(script, tmp_path)
    assert ei.value.args == (0,)
    assert slept == [1.0]
    (args, kwargs), = popen_calls
    assert args[0][0] == sys.executable and args[0][1] == str(script)
    assert kwargs["cwd"] == str(tmp_path)
    assert kwargs["env"]["UPDATE_ON_START"] == "0"
    assert kwargs["close_fds"] is True
    assert kwargs["creationflags"] == ((0x00000008 | 0x00000200) if os.name == "nt" else 0)


def test_restart_passes_through_unicode_path_and_spaces(monkeypatch, tmp_path):
    captured = {}
    monkeypatch.setattr(restart.time, "sleep", lambda s: None)
    monkeypatch.setattr(restart.subprocess, "Popen", lambda a, **k: captured.update(argv=a, **k))
    monkeypatch.setattr(restart.os, "_exit", _raise_exit)
    folder = tmp_path / "Мой сервер"
    folder.mkdir()
    with pytest.raises(_Exit):
        restart.restart_process(folder / "ytdl server.py", folder, delay=0)
    assert captured["argv"][1] == str(folder / "ytdl server.py")
    assert captured["cwd"] == str(folder)
