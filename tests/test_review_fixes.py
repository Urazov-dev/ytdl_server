"""Fixes from the split-modules review: lost + queued Whisper jobs, double transcribe click,
layer imports (services do not load adapters), start-up update, periodic loop, port wait."""
import socket
import subprocess
import sys
import threading
import time

import pytest

from errors import Conflict
from jobs.store import JobStore
from transcribe.service import LOST, next_tr_state
from tests.test_transcribe_service import FakeWhisper, env, make_done_job  # noqa: F401 (fixture)

NOW = 1_000_000.0


def _entry(path):
    return None


def test_lost_job_next_to_queued_job_stays_queued_without_keyerror():
    tr = {"status": "queued", "progress": 0, "ahead": None, "wids": ["a", "b"], "files": [], "error": None}
    states = [{"status": "error", "error": LOST}, {"status": "queued", "created": 50.0}]
    queue = [{"id": "x", "status": "running", "created": 10.0}, {"id": "b", "status": "queued", "created": 50.0}]
    new = next_tr_state(tr, states, queue, _entry, NOW)
    assert new["status"] == "queued" and new["ahead"] == 1


def test_only_states_without_created_give_unknown_place_in_queue():
    tr = {"status": "queued", "wids": ["a"], "files": []}
    new = next_tr_state(tr, [{"status": "queued"}], [{"id": "x", "status": "queued", "created": 1.0}], _entry, NOW)
    assert new["status"] == "queued" and new["ahead"] is None


def test_try_flag_is_set_once_and_cleared():
    store = JobStore()
    job = {"id": "j"}
    store.add(job)
    assert store.try_flag(job, "_k") is True
    assert store.try_flag(job, "_k") is False
    store.clear_flag(job, "_k")
    assert "_k" not in job and store.try_flag(job, "_k") is True


def test_second_transcribe_while_first_is_submitting_is_409(env):  # noqa: F811
    job = make_done_job(env)
    entered, release = threading.Event(), threading.Event()
    real_submit = env.client.submit

    def slow_submit(*a, **kw):
        entered.set()
        release.wait(5)
        return real_submit(*a, **kw)

    env.client.submit = slow_submit
    t = threading.Thread(target=env.svc.start, args=(job["id"],))
    t.start()
    assert entered.wait(5)
    with pytest.raises(Conflict):
        env.svc.start(job["id"])
    release.set()
    t.join(5)
    assert job["tr"]["status"] == "queued" and "_tr_submitting" not in job


def test_failed_submit_clears_the_flag_so_retry_works(env):  # noqa: F811
    from errors import UpstreamError
    from transcribe.whisper_error import WhisperError
    job = make_done_job(env)
    real_submit = env.client.submit
    env.client.submit = lambda *a, **kw: (_ for _ in ()).throw(WhisperError("Whisper-сервер недоступен"))
    with pytest.raises(UpstreamError):
        env.svc.start(job["id"])
    assert "_tr_submitting" not in job
    env.client.submit = real_submit
    env.svc.start(job["id"])
    assert job["tr"]["status"] == "queued"


@pytest.mark.parametrize("module, banned", [
    ("download.service", "yt_dlp"),
    ("transcribe.service", "transcribe.whisper_client"),
    ("jobs.service", "download"),
])
def test_services_do_not_import_adapters_or_other_features(module, banned):
    code = (f"import sys, {module}; "
            f"bad = [m for m in sys.modules if m == {banned!r} or m.startswith({banned!r} + '.')]; "
            "print(bad); sys.exit(1 if bad else 0)")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                       cwd=str(__import__("pathlib").Path(__file__).resolve().parent.parent))
    assert r.returncode == 0, r.stdout + r.stderr


def test_update_on_start_logs_and_returns_result():
    from update.service import update_on_start
    assert update_on_start(lambda: (True, "a\nSuccessfully installed yt-dlp")) is True
    assert update_on_start(lambda: (False, "")) is False


def test_start_periodic_survives_errors():
    from runtime.periodic import start_periodic
    calls = []

    def fn():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")

    start_periodic(fn, 0.01)
    end = time.time() + 5
    while len(calls) < 3 and time.time() < end:
        time.sleep(0.01)
    assert len(calls) >= 3


def test_wait_port_free_returns_at_once_for_free_port_and_times_out_for_busy():
    from runtime.port_wait import wait_port_free
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    t = time.time()
    wait_port_free("127.0.0.1", port, timeout=5)
    assert time.time() - t < 1
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        t = time.time()
        wait_port_free("127.0.0.1", busy.getsockname()[1], timeout=1.5)
        assert time.time() - t >= 1
