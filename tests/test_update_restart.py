"""Restart helper (update/restart.py): detached copy with the update off; os._exit and Popen are faked."""

import os
import sys
import threading

import pytest

from update import restart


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
    ((args, kwargs),) = popen_calls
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


def test_start_restart_calls_on_failure_when_the_restart_raises(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise OSError("cannot start python")

    failed = threading.Event()
    monkeypatch.setattr(restart.time, "sleep", lambda s: None)
    monkeypatch.setattr(restart.subprocess, "Popen", boom)
    monkeypatch.setattr(restart.os, "_exit", _raise_exit)
    restart.start_restart(tmp_path / "ytdl_server.py", tmp_path, failed.set)
    assert failed.wait(5)
