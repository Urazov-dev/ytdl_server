"""Transcription: next_tr_state (pure) and TranscribeService start/poll (fake Whisper client, real JobService)."""

import shutil
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from helpers import assert_not_imported

from download.presets import QUALITY
from errors import Conflict, InvalidInput, NotFound, Unavailable, UpstreamError
from jobs.service import JobService
from jobs.storage import Storage
from jobs.store import JobStore
from transcribe.service import LOST, TranscribeService, media_files, next_tr_state
from transcribe.whisper_client import WhisperError

NOW = 5000.0


def _tr(**kw):
    base = {"status": "queued", "progress": 0, "ahead": None, "wids": ["w1"], "files": [], "error": None, "note": None}
    base.update(kw)
    return base


def _entry(p):
    """Fake Storage.file_entry: names containing 'missing' do not exist on disk."""
    if "missing" in p:
        return None
    return {"name": Path(p).name, "size": 1}


# ---- next_tr_state (pure)
def test_all_done_collects_outputs_and_finishes():
    states = [{"status": "done", "outputs": ["/d/a.txt", "/d/b.srt"]}]
    new = next_tr_state(_tr(), states, [], lambda p: {"name": Path(p).name, "size": 2}, NOW)
    assert new["status"] == "done" and new["progress"] == 100
    assert [f["name"] for f in new["files"]] == ["a.txt", "b.srt"]
    assert new["error"] is None and new["finished"] == NOW and new["ahead"] is None


def test_outputs_that_are_missing_on_disk_are_dropped():
    states = [{"status": "done", "outputs": ["/d/a.txt", "/d/missing.txt"]}]
    new = next_tr_state(_tr(), states, [], _entry, NOW)
    assert [f["name"] for f in new["files"]] == ["a.txt"]


def test_partial_error_with_some_files_is_done_and_keeps_error_text():
    states = [{"status": "done", "outputs": ["/d/a.txt"]}, {"status": "error", "error": "decode failed"}]
    new = next_tr_state(_tr(wids=["w1", "w2"]), states, [], _entry, NOW)
    assert new["status"] == "done"
    assert new["error"] == "decode failed"


def test_all_error_without_files_is_error():
    states = [{"status": "error", "error": "bad audio"}, {"status": "error"}]
    new = next_tr_state(_tr(wids=["w1", "w2"]), states, [], _entry, NOW)
    assert new["status"] == "error"
    assert new["error"] == "bad audio; ошибка"


def test_all_error_with_files_present_is_done_not_error():
    states = [{"status": "error", "error": "x", "outputs": ["/d/a.txt"]}]
    assert next_tr_state(_tr(), states, [], _entry, NOW)["status"] == "done"


def test_error_text_is_capped_at_600_characters():
    states = [{"status": "error", "error": "Ж" * 1000}]
    assert len(next_tr_state(_tr(), states, [], _entry, NOW)["error"]) == 600


def test_running_progress_is_rounded_average_and_missing_progress_counts_as_zero():
    states = [
        {"status": "running", "progress": 10},
        {"status": "running", "progress": 21},
        {"status": "queued", "created": 1},
    ]
    new = next_tr_state(_tr(wids=["w1", "w2", "w3"]), states, [], _entry, NOW)
    assert new["status"] == "running" and new["progress"] == round((10 + 21 + 0) / 3)
    assert new["ahead"] is None


def test_queued_ahead_counts_only_older_active_jobs_not_ours():
    states = [{"status": "queued", "created": 100.0}]
    queue = [
        {"id": "old-active", "status": "running", "created": 50.0},  # ahead
        {"id": "old-queued", "status": "queued", "created": 60.0},  # ahead
        {"id": "old-done", "status": "done", "created": 40.0},  # finished: not ahead
        {"id": "newer", "status": "queued", "created": 200.0},  # behind us
        {"id": "w1", "status": "queued", "created": 10.0},  # our own job: excluded
    ]
    new = next_tr_state(_tr(wids=["w1"]), states, queue, _entry, NOW)
    assert new["status"] == "queued" and new["ahead"] == 2


def test_queued_with_unknown_queue_gives_zero_ahead():
    new = next_tr_state(_tr(), [{"status": "queued", "created": 1.0}], [], _entry, NOW)
    assert new["ahead"] == 0


def test_next_tr_state_does_not_mutate_input_tr():
    tr = _tr()
    before = dict(tr)
    next_tr_state(tr, [{"status": "done", "outputs": []}], [], _entry, NOW)
    assert tr == before


def test_next_tr_state_clears_note_on_new_answer():
    new = next_tr_state(_tr(note="Whisper is down"), [{"status": "running", "progress": 5}], [], _entry, NOW)
    assert new["note"] is None


def test_empty_wids_must_not_report_done():
    new = next_tr_state(_tr(wids=[]), [], [], _entry, NOW)
    assert new["status"] == "error"


def test_lost_job_next_to_queued_job_stays_queued_without_keyerror():
    # Regression (PR #4): a lost Whisper job next to a queued one raised KeyError.
    tr = _tr(wids=["a", "b"])
    states = [{"status": "error", "error": LOST}, {"status": "queued", "created": 50.0}]
    queue = [{"id": "x", "status": "running", "created": 10.0}, {"id": "b", "status": "queued", "created": 50.0}]
    new = next_tr_state(tr, states, queue, _entry, NOW)
    assert new["status"] == "queued" and new["ahead"] == 1


def test_only_states_without_created_give_unknown_place_in_queue():
    tr = _tr()
    new = next_tr_state(tr, [{"status": "queued"}], [{"id": "x", "status": "queued", "created": 1.0}], _entry, NOW)
    assert new["status"] == "queued" and new["ahead"] is None


def test_media_files_filters_by_extension_case_insensitive():
    job = {
        "files": [
            {"name": "a.MP4"},
            {"name": "b.srt"},
            {"name": "Лекция.MKV"},
            {"name": "c.opus"},
            {"name": "d.json"},
            {"name": "noext"},
        ]
    }
    assert media_files(job) == ["a.MP4", "Лекция.MKV", "c.opus"]
    assert media_files({}) == [] and media_files({"files": None}) == []


# ---- TranscribeService with a fake Whisper client
class FakeWhisper:
    def __init__(self):
        self.submits = []
        self.jobs = {}
        self.queue = []
        self.submit_error = None
        self.get_errors = {}
        self.list_error = None
        self.next_wid = 0

    def submit(self, path, output_dir, formats=""):
        if self.submit_error is not None:
            raise self.submit_error
        self.submits.append((path, output_dir, formats))
        self.next_wid += 1
        return [f"w{self.next_wid}"]

    def get_job(self, wid):
        if wid in self.get_errors:
            raise self.get_errors[wid]
        return self.jobs[wid]

    def list_jobs(self):
        if self.list_error is not None:
            raise self.list_error
        return self.queue


_seq = iter(range(10_000))


@pytest.fixture
def env(tmp_path):
    store = JobStore()
    storage = Storage(tmp_path / "storage", tmp_path / "fallback")
    jobs = JobService(store, storage, lambda job: None, keep_days=7, qualities=QUALITY)
    client = FakeWhisper()
    svc = TranscribeService(jobs, store, storage, client, formats="md,srt")
    return SimpleNamespace(store=store, storage=storage, jobs=jobs, client=client, svc=svc, tmp=tmp_path)


def make_done_job(env, names=("video.mp4",), status="done", **extra):
    jid = f"t-{next(_seq)}"
    d = env.storage.create_job_dir(jid)
    files = []
    for n in names:
        (d / n).write_bytes(b"x")
        files.append({"name": n, "size": 1})
    job = {
        "id": jid,
        "dir": str(d),
        "url": "https://e.x/v",
        "quality": "compat",
        "status": status,
        "files": files,
        "created": time.time(),
    }
    job.update(extra)
    env.store.add(job)
    return job


def disabled_service(env):
    return TranscribeService(env.jobs, env.store, env.storage, None, "")


# ---- start
def test_start_when_disabled_is_400_even_for_unknown_job(env):
    svc = disabled_service(env)
    with pytest.raises(InvalidInput) as ei:
        svc.start("does-not-exist")  # the feature check runs before the job lookup
    assert ei.value.message == "Распознавание выключено (WHISPER_URL пуст)"
    assert svc.enabled is False


def test_start_unknown_job_is_404(env):
    with pytest.raises(NotFound):
        env.svc.start("nope")


def test_start_job_not_done_is_409(env):
    job = make_done_job(env, status="running")
    with pytest.raises(Conflict) as ei:
        env.svc.start(job["id"])
    assert ei.value.message == "Файл ещё не скачан"


@pytest.mark.parametrize("tr_status", ["queued", "running"])
def test_start_while_transcription_active_is_409_and_submits_nothing(env, tr_status):
    job = make_done_job(env, tr={"status": tr_status})
    with pytest.raises(Conflict) as ei:
        env.svc.start(job["id"])
    assert ei.value.message == "Уже распознаётся"
    assert env.client.submits == []


@pytest.mark.parametrize("tr_status", ["done", "error"])
def test_start_again_after_finished_transcription_is_allowed(env, tr_status):
    job = make_done_job(env, tr={"status": tr_status, "files": []})
    env.svc.start(job["id"])
    assert job["tr"]["status"] == "queued"


def test_start_offline_folder_is_503_before_submit(env):
    job = make_done_job(env)
    shutil.rmtree(job["dir"])
    with pytest.raises(Unavailable):
        env.svc.start(job["id"])
    assert env.client.submits == []


def test_start_without_media_is_400_and_no_submit(env):
    job = make_done_job(env, names=("notes.txt", "cover.jpg"))
    with pytest.raises(InvalidInput) as ei:
        env.svc.start(job["id"])
    assert ei.value.message == "Нет аудио или видео для распознавания"
    assert env.client.submits == []


def test_start_submits_each_media_file_with_formats_and_queues_state(env):
    job = make_done_job(env, names=("Лекция 1 [ab].MKV", "a.mp3", "notes.txt", "c.srt"))
    out = env.svc.start(job["id"])
    assert out is job
    assert [Path(p).name for p, _, _ in env.client.submits] == ["Лекция 1 [ab].MKV", "a.mp3"]
    assert all(fmt == "md,srt" for _, _, fmt in env.client.submits)
    assert all(Path(od) == Path(job["dir"]) for _, od, _ in env.client.submits)
    assert job["tr"]["status"] == "queued" and job["tr"]["wids"] == ["w1", "w2"]
    assert job["tr"]["files"] == [] and job["tr"]["error"] is None
    assert (Path(job["dir"]) / "job.json").is_file()


def test_start_whisper_error_is_502_and_leaves_job_untouched(env):
    job = make_done_job(env)
    env.client.submit_error = WhisperError("Whisper 500: boom", 500)
    with pytest.raises(UpstreamError) as ei:
        env.svc.start(job["id"])
    assert ei.value.status == 502 and ei.value.message == "Whisper 500: boom"
    assert "tr" not in job


def test_start_error_on_second_file_leaves_first_submitted_job_orphaned(env):
    # Documented behaviour: the first Whisper job already runs, the user gets 502 and no tr state.
    job = make_done_job(env, names=("a.mp4", "b.mp4"))
    calls = {"n": 0}
    original = env.client.submit

    def flaky(path, output_dir, formats=""):
        calls["n"] += 1
        if calls["n"] == 2:
            raise WhisperError("Whisper 503: busy", 503)
        return original(path, output_dir, formats)

    env.client.submit = flaky
    with pytest.raises(UpstreamError):
        env.svc.start(job["id"])
    assert len(env.client.submits) == 1
    assert "tr" not in job


# ---- poll_once / _poll_job
def _start_queued(env, names=("video.mp4",)):
    job = make_done_job(env, names=names)
    env.svc.start(job["id"])
    return job


def test_poll_marks_running_and_saves_only_on_status_change(env, monkeypatch):
    job = _start_queued(env)
    saves = []
    monkeypatch.setattr(env.storage, "save_job", lambda j: saves.append(j["tr"]["status"]))
    env.client.jobs = {"w1": {"status": "running", "progress": 40}}
    env.svc.poll_once()
    assert job["tr"]["status"] == "running" and job["tr"]["progress"] == 40
    env.client.jobs = {"w1": {"status": "running", "progress": 55}}
    env.svc.poll_once()
    assert job["tr"]["progress"] == 55
    assert saves == ["running"]  # second poll: same status, no save


def test_poll_finished_job_gets_transcript_files(env):
    job = _start_queued(env)
    txt = Path(job["dir"]) / "video.txt"
    txt.write_text("hello", encoding="utf-8")
    env.client.jobs = {"w1": {"status": "done", "outputs": [str(txt), str(Path(job["dir"]) / "gone.txt")]}}
    env.svc.poll_once()
    assert job["tr"]["status"] == "done"
    assert job["tr"]["files"] == [{"name": "video.txt", "size": 5}]


def test_poll_whisper_lost_job_404_becomes_error_with_hint(env):
    job = _start_queued(env)
    env.client.get_errors = {"w1": WhisperError("Whisper 404: not found", 404)}
    env.svc.poll_once()
    assert job["tr"]["status"] == "error"
    assert job["tr"]["error"] == LOST


def test_poll_whisper_outage_keeps_state_and_sets_note(env):
    job = _start_queued(env)
    env.client.get_errors = {"w1": WhisperError("Whisper-сервер недоступен (x): refused", None)}
    env.svc.poll_once()
    assert job["tr"]["status"] == "queued"
    assert job["tr"]["note"] == "Whisper-сервер недоступен (x): refused"
    # Whisper back: the note goes away on the next successful answer.
    env.client.get_errors = {}
    env.client.jobs = {"w1": {"status": "running", "progress": 1}}
    env.svc.poll_once()
    assert job["tr"]["note"] is None and job["tr"]["status"] == "running"


def test_poll_outage_on_500_is_also_kept_waiting_not_error(env):
    job = _start_queued(env)
    env.client.get_errors = {"w1": WhisperError("Whisper 500: oops", 500)}
    env.svc.poll_once()
    assert job["tr"]["status"] == "queued" and job["tr"]["note"] == "Whisper 500: oops"


def test_poll_queue_list_failure_only_leaves_ahead_zero(env):
    job = _start_queued(env)
    env.client.list_error = WhisperError("down", None)
    env.client.jobs = {"w1": {"status": "queued", "created": 1.0}}
    env.svc.poll_once()
    assert job["tr"]["status"] == "queued" and job["tr"]["ahead"] == 0


def test_poll_one_broken_job_does_not_stop_the_others(env):
    bad = _start_queued(env)
    good = _start_queued(env)
    env.client.get_errors = {"w1": RuntimeError("unexpected bug")}  # not a WhisperError: escapes _poll_job
    env.client.jobs = {"w2": {"status": "running", "progress": 7}}
    env.svc.poll_once()
    assert good["tr"]["status"] == "running" and good["tr"]["progress"] == 7
    assert bad["tr"]["status"] == "queued"


def test_poll_once_does_nothing_without_active_jobs_or_client(env):
    env.client.list_error = AssertionError("must not be called")
    env.svc.poll_once()  # no transcriptions at all
    disabled_service(env).poll_once()  # feature off


def test_poll_once_ignores_finished_transcriptions(env):
    job = make_done_job(env, tr={"status": "done", "files": [], "wids": ["w9"]})
    env.client.get_errors = {"w9": AssertionError("must not poll finished jobs")}
    env.svc.poll_once()
    assert job["tr"]["status"] == "done"


# ---- double submit (regression, PR #4)
def test_second_transcribe_while_first_is_submitting_is_409(env):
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


def test_failed_submit_clears_the_flag_so_retry_works(env):
    job = make_done_job(env)
    real_submit = env.client.submit
    env.client.submit = lambda *a, **kw: (_ for _ in ()).throw(WhisperError("Whisper-сервер недоступен"))
    with pytest.raises(UpstreamError):
        env.svc.start(job["id"])
    assert "_tr_submitting" not in job
    env.client.submit = real_submit
    env.svc.start(job["id"])
    assert job["tr"]["status"] == "queued"


def test_service_does_not_import_the_whisper_adapter():
    assert_not_imported("transcribe.service", "transcribe.whisper_client")
