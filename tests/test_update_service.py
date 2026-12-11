"""UpdateService rules (update/service.py) with fake pip and restart; update_on_start result."""

import threading
from types import SimpleNamespace

import pytest

from download.presets import QUALITY
from errors import Conflict, Failed
from jobs.service import JobService
from jobs.storage import Storage
from jobs.store import JobStore
from update.service import UpdateService, update_on_start


@pytest.fixture
def env(tmp_path):
    store = JobStore()
    jobs = JobService(store, Storage(tmp_path / "s", tmp_path / "f"), lambda job: None, keep_days=7, qualities=QUALITY)
    calls = SimpleNamespace(pip=0, restart=0, on_failure=None, pip_result=(True, "Successfully installed yt-dlp"))

    def fake_pip():
        calls.pip += 1
        return calls.pip_result

    def fake_schedule(on_failure):
        calls.restart += 1
        calls.on_failure = on_failure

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


def test_update_on_start_logs_and_returns_result():
    assert update_on_start(lambda: (True, "a\nSuccessfully installed yt-dlp")) is True
    assert update_on_start(lambda: (False, "")) is False


def test_second_update_while_pip_runs_is_409(env):
    entered, release = threading.Event(), threading.Event()

    def slow_pip():
        env.calls.pip += 1
        entered.set()
        release.wait(5)
        return (True, "Successfully installed yt-dlp")

    env.svc.pip_update = slow_pip
    t = threading.Thread(target=env.svc.update)
    t.start()
    assert entered.wait(5)
    with pytest.raises(Conflict) as ei:
        env.svc.update()
    assert ei.value.status == 409
    release.set()
    t.join(5)
    assert env.calls.pip == 1 and env.calls.restart == 1  # the second click ran no pip and no restart


@pytest.mark.parametrize("cause", ["pip_failed", "downloads_busy"])
def test_retry_works_after_a_failed_or_refused_update(env, cause):
    # The lock is released on any exception, so the user can click again.
    if cause == "pip_failed":
        env.calls.pip_result = (False, "boom")
        with pytest.raises(Failed):
            env.svc.update()
        env.calls.pip_result = (True, "Successfully installed yt-dlp")
    else:
        _add(env, "running")
        with pytest.raises(Conflict):
            env.svc.update()
        env.store.remove("j-running")
    assert env.svc.update()["restarting"] is True
    assert env.calls.restart == 1


def test_update_after_success_is_409_until_the_process_restarts(env):
    env.svc.update()
    with pytest.raises(Conflict) as ei:
        env.svc.update()
    assert ei.value.status == 409
    assert env.calls.pip == 1 and env.calls.restart == 1


def test_failed_restart_frees_the_update_button(env):
    env.svc.update()
    env.calls.on_failure()  # the restart thread failed: the process keeps running the old code
    env.svc.update()
    assert env.calls.pip == 2 and env.calls.restart == 2
