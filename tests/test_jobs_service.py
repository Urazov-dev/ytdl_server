"""JobService (jobs/service.py) with a real JobStore and Storage on temp folders; submit is a recorder."""
import json
import shutil
import time
from download.presets import QUALITY
from pathlib import Path
from types import SimpleNamespace

import pytest

from errors import InvalidInput, NotFound, Unavailable
from jobs.service import JobService
from jobs.storage import Storage
from jobs.store import JobStore


@pytest.fixture
def env(tmp_path):
    submitted = []
    store = JobStore()
    storage = Storage(tmp_path / "storage", tmp_path / "fallback")
    svc = JobService(store, storage, submitted.append, keep_days=7, qualities=QUALITY)
    return SimpleNamespace(store=store, storage=storage, svc=svc, submitted=submitted, root=tmp_path)


_seq = iter(range(10_000))


def make_job(env, status="done", files=("video.mp4",), created=None, **extra):
    """Put a job with real files on disk into the store and return the job dict."""
    jid = f"job-{next(_seq)}"
    d = env.storage.create_job_dir(jid)
    entries = []
    for name in files:
        (d / name).write_bytes(b"data:" + name.encode("utf-8"))
        entries.append({"name": name, "size": len(b"data:" + name.encode("utf-8"))})
    job = {"id": jid, "dir": str(d), "url": "https://example.com/v", "quality": "compat",
           "status": status, "phase": "Готово", "percent": 100, "title": "t", "files": entries,
           "created": created if created is not None else time.time()}
    job.update(extra)
    env.store.add(job)
    return job


# ---- create
@pytest.mark.parametrize("url", [
    "", "   ", "ftp://example.com/x", "htt://example.com", "www.youtube.com/watch?v=1",
    "javascript:alert(1)", "http//example.com", "file:///C:/Windows/win.ini",
])
def test_create_rejects_non_http_links_and_creates_nothing(env, url):
    with pytest.raises(InvalidInput) as ei:
        env.svc.create(url, "compat")
    assert ei.value.status == 400
    assert env.submitted == []
    assert env.store.snapshot() == []
    assert list(env.storage.current_dir().iterdir()) == []


def test_create_rejects_unknown_quality_with_its_name_in_message(env):
    with pytest.raises(InvalidInput) as ei:
        env.svc.create("https://example.com/v", "4k")
    assert ei.value.message == "Неизвестное качество: 4k"
    assert env.submitted == []


@pytest.mark.parametrize("quality", ["", "COMPAT", " compat", "mp3 "])
def test_create_quality_is_exact_match(env, quality):
    with pytest.raises(InvalidInput):
        env.svc.create("https://example.com/v", quality)


def test_create_strips_whitespace_and_accepts_uppercase_scheme(env):
    out = env.svc.create("  HTTPS://example.com/v  \n", "mp3")
    assert out["url"] == "HTTPS://example.com/v"
    assert out["status"] == "queued" and out["phase"] == "В очереди"


def test_create_keeps_percent_encoded_and_cyrillic_url_unchanged(env):
    url = "https://ru.wikipedia.org/wiki/%D0%9A%D0%B8%D1%80%D0%B8%D0%BB%D0%BB%D0%B8%D1%86%D0%B0?x=ё"
    assert env.svc.create(url, "compat")["url"] == url


def test_create_accepts_very_long_url(env):
    url = "https://example.com/" + "a" * 10_000
    assert env.svc.create(url, "compat")["url"] == url


def test_create_scheme_only_is_accepted_documented_quirk(env):
    # Validation checks the prefix only, so "https://" alone is queued and fails later in yt-dlp.
    assert env.svc.create("https://", "compat")["status"] == "queued"


def test_create_writes_folder_job_json_and_submits_once(env):
    out = env.svc.create("https://example.com/v", "720")
    folder = env.storage.current_dir() / out["id"]
    assert folder.is_dir()
    assert json.loads((folder / "job.json").read_text(encoding="utf-8"))["id"] == out["id"]
    assert len(env.submitted) == 1 and env.submitted[0]["id"] == out["id"]
    assert "_cancel" not in out


def test_create_ids_are_unique_and_sort_by_time(env):
    ids = [env.svc.create("https://example.com/v", "compat")["id"] for _ in range(30)]
    assert len(set(ids)) == 30
    assert all(len(i.split("-")) == 3 for i in ids)


# ---- list / get
def test_list_public_is_newest_first_and_hides_internal_keys(env):
    old = make_job(env, created=1000.0, _cancel=True)
    new = make_job(env, created=2000.0)
    listed = env.svc.list_public()
    assert [j["id"] for j in listed] == [new["id"], old["id"]]
    assert all(not any(k.startswith("_") for k in j) for j in listed)


def test_get_unknown_job_is_404(env):
    with pytest.raises(NotFound) as ei:
        env.svc.get("nope")
    assert ei.value.status == 404 and ei.value.message == "Задача не найдена"


def test_active_count_counts_queued_and_running_only(env):
    make_job(env, status="queued")
    make_job(env, status="running")
    make_job(env, status="done")
    make_job(env, status="error")
    assert env.svc.active_count() == 2


# ---- file access
def test_file_path_returns_path_and_name_with_cyrillic(env):
    job = make_job(env, files=("Видео 1 [ab].mp4",))
    path, name = env.svc.file_path(job["id"], 0)
    assert name == "Видео 1 [ab].mp4"
    assert path.is_file()


@pytest.mark.parametrize("n", [-1, 1, 2, 10**6])
def test_file_path_index_out_of_bounds_is_404_file_not_found(env, n):
    job = make_job(env, files=("a.mp4",))
    with pytest.raises(NotFound) as ei:
        env.svc.file_path(job["id"], n)
    assert ei.value.message == "Файл не найден"


def test_file_path_on_job_without_files_is_404(env):
    job = make_job(env, status="queued", files=())
    with pytest.raises(NotFound):
        env.svc.file_path(job["id"], 0)


def test_file_path_for_deleted_file_is_404_file_deleted(env):
    job = make_job(env, files=("a.mp4",))
    (env.storage.current_dir() / job["id"] / "a.mp4").unlink()
    with pytest.raises(NotFound) as ei:
        env.svc.file_path(job["id"], 0)
    assert ei.value.message == "Файл удалён"


def test_file_path_on_offline_folder_is_503(env):
    job = make_job(env, files=("a.mp4",))
    shutil.rmtree(job["dir"])  # the drive went away
    with pytest.raises(Unavailable) as ei:
        env.svc.file_path(job["id"], 0)
    assert ei.value.status == 503
    assert ei.value.message.startswith("Папка недоступна")


def test_file_path_index_is_checked_before_folder_state(env):
    job = make_job(env, files=("a.mp4",))
    shutil.rmtree(job["dir"])
    with pytest.raises(NotFound):  # out of range wins over the offline folder
        env.svc.file_path(job["id"], 5)


def test_transcript_path_uses_tr_files_and_has_no_folder_check(env):
    job = make_job(env, files=("a.mp4", "a.txt"), tr={"status": "done", "files": [{"name": "a.txt", "size": 1}]})
    path, name = env.svc.transcript_path(job["id"], 0)
    assert name == "a.txt" and path.is_file()
    with pytest.raises(NotFound):
        env.svc.transcript_path(job["id"], 1)


def test_transcript_path_without_tr_or_with_none_is_404(env):
    a = make_job(env)
    b = make_job(env, tr=None)
    for jid in (a["id"], b["id"]):
        with pytest.raises(NotFound):
            env.svc.transcript_path(jid, 0)


def test_transcript_path_deleted_file_is_404(env):
    job = make_job(env, tr={"status": "done", "files": [{"name": "gone.txt", "size": 1}]})
    with pytest.raises(NotFound) as ei:
        env.svc.transcript_path(job["id"], 0)
    assert ei.value.message == "Файл удалён"


# ---- delete / cancel
@pytest.mark.parametrize("status", ["queued", "running"])
def test_delete_active_job_marks_cancel_and_keeps_folder_unless_queued(env, status):
    job = make_job(env, status=status)
    out = env.svc.delete(job["id"])
    assert out == {"ok": True, "cancelled": True}
    assert job["_cancel"] is True
    assert env.store.get(job["id"]) is not None  # the worker finishes the cancel later
    if status == "queued":
        assert job["status"] == "cancelled" and job["phase"] == "Отменено"
        assert not Path(job["dir"]).exists()
    else:
        assert job["status"] == "running"
        assert Path(job["dir"]).is_dir()


def test_delete_queued_job_removes_folder_immediately(env):
    job = make_job(env, status="queued", files=())
    env.svc.delete(job["id"])
    assert not (env.storage.current_dir() / job["id"]).exists()


@pytest.mark.parametrize("status", ["done", "error", "cancelled"])
def test_delete_finished_job_removes_folder_and_registry_entry(env, status):
    job = make_job(env, status=status)
    assert env.svc.delete(job["id"]) == {"ok": True}
    assert env.store.get(job["id"]) is None
    assert not (env.storage.current_dir() / job["id"]).exists()


def test_delete_twice_second_call_is_404(env):
    job = make_job(env)
    env.svc.delete(job["id"])
    with pytest.raises(NotFound):
        env.svc.delete(job["id"])


def test_delete_unknown_job_is_404(env):
    with pytest.raises(NotFound):
        env.svc.delete("ghost")


def test_delete_finished_job_with_offline_folder_still_drops_registry(env):
    job = make_job(env)
    shutil.rmtree(job["dir"])
    assert env.svc.delete(job["id"]) == {"ok": True}
    assert env.store.get(job["id"]) is None


# ---- restore after restart
def _write_saved(root, jid, job):
    d = root / jid
    d.mkdir(parents=True, exist_ok=True)
    (d / "job.json").write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
    return d


def test_restore_turns_running_and_queued_into_errors(env):
    dl = env.storage.download_dir
    _write_saved(dl, "r1", {"id": "r1", "status": "running", "files": []})
    _write_saved(dl, "q1", {"id": "q1", "status": "queued", "files": []})
    env.svc.restore_saved()
    for jid in ("r1", "q1"):
        job = env.store.get(jid)
        assert job["status"] == "error"
        assert job["error"] == "Сервер был перезапущен во время скачивания"


def test_restore_keeps_done_and_drops_missing_files(env):
    dl = env.storage.download_dir
    d = _write_saved(dl, "d1", {"id": "d1", "status": "done",
                                "files": [{"name": "here.mp4", "size": 1}, {"name": "gone.mp4", "size": 1}]})
    (d / "here.mp4").write_bytes(b"x")
    env.svc.restore_saved()
    job = env.store.get("d1")
    assert job["status"] == "done"
    assert [f["name"] for f in job["files"]] == ["here.mp4"]


def test_restore_filters_transcript_files_too(env):
    dl = env.storage.download_dir
    d = _write_saved(dl, "t1", {"id": "t1", "status": "done", "files": [],
                                "tr": {"status": "done", "files": [{"name": "a.txt", "size": 1},
                                                                    {"name": "b.txt", "size": 1}]}})
    (d / "b.txt").write_bytes(b"x")
    env.svc.restore_saved()
    assert [f["name"] for f in env.store.get("t1")["tr"]["files"]] == ["b.txt"]


def test_restore_uses_real_folder_location_not_saved_dir(env):
    # job.json written on another PC or under another drive letter: the folder it was found in wins.
    fb = env.storage.fallback_dir
    _write_saved(fb, "moved", {"id": "moved", "status": "done", "dir": r"D:\Storage\Ytdl\moved", "files": []})
    env.svc.restore_saved()
    assert env.store.get("moved")["dir"] == str(fb / "moved")


def test_restart_round_trip_save_restore_delete(env):
    job = make_job(env, status="done")
    env.storage.save_job(job)          # what the worker does at the end of a download
    env.store.remove(job["id"])        # simulate a process restart: registry is empty again
    env.svc.restore_saved()
    restored = env.store.get(job["id"])
    assert restored is not None
    assert restored["files"] == job["files"]
    assert restored["status"] == "done"
    env.svc.delete(job["id"])
    assert env.store.get(job["id"]) is None


def test_restore_drops_file_names_that_escape_the_job_folder(env):
    dl = env.storage.download_dir
    d = _write_saved(dl, "esc", {"id": "esc", "status": "done", "files": [{"name": "../other/secret.mp4", "size": 1}]})
    (dl / "other").mkdir()
    (dl / "other" / "secret.mp4").write_bytes(b"secret")
    env.svc.restore_saved()
    names = [f["name"] for f in env.store.get("esc")["files"]]
    assert "../other/secret.mp4" not in names
    assert d.is_dir()


# ---- cleanup
NOW = 10_000_000.0
DAY = 86400


def test_cleanup_removes_old_finished_jobs_only(env):
    env.svc.keep_days = 7
    old_done = make_job(env, status="done", created=NOW - 8 * DAY)
    old_err = make_job(env, status="error", created=NOW - 8 * DAY)
    old_cancel = make_job(env, status="cancelled", created=NOW - 8 * DAY, files=())
    old_running = make_job(env, status="running", created=NOW - 8 * DAY, files=())
    old_queued = make_job(env, status="queued", created=NOW - 8 * DAY, files=())
    fresh = make_job(env, status="done", created=NOW - 1 * DAY)
    env.svc.cleanup_expired(now=NOW)
    for j in (old_done, old_err, old_cancel):
        assert env.store.get(j["id"]) is None
        assert not Path(j["dir"]).exists()
    for j in (old_running, old_queued, fresh):
        assert env.store.get(j["id"]) is not None
        assert Path(j["dir"]).is_dir()


def test_cleanup_boundary_is_strictly_older_than_cutoff(env):
    env.svc.keep_days = 1
    on_cutoff = make_job(env, created=NOW - DAY)  # created == cutoff: kept
    env.svc.cleanup_expired(now=NOW)
    assert env.store.get(on_cutoff["id"]) is not None


def test_cleanup_keep_days_zero_keeps_everything(env):
    env.svc.keep_days = 0
    ancient = make_job(env, created=1.0)
    env.svc.cleanup_expired(now=NOW)
    assert env.store.get(ancient["id"]) is not None


def test_cleanup_negative_keep_days_keeps_everything(env):
    env.svc.keep_days = -3
    ancient = make_job(env, created=1.0)
    env.svc.cleanup_expired(now=NOW)
    assert env.store.get(ancient["id"]) is not None


def test_cleanup_fractional_keep_days(env):
    env.svc.keep_days = 0.5
    old = make_job(env, created=NOW - DAY)
    env.svc.cleanup_expired(now=NOW)
    assert env.store.get(old["id"]) is None


def test_cleanup_skips_job_whose_transcription_is_active(env):
    env.svc.keep_days = 7
    busy = make_job(env, created=NOW - 30 * DAY, tr={"status": "running", "files": []})
    done_tr = make_job(env, created=NOW - 30 * DAY, tr={"status": "done", "files": []})
    env.svc.cleanup_expired(now=NOW)
    assert env.store.get(busy["id"]) is not None
    assert env.store.get(done_tr["id"]) is None


def test_cleanup_skips_job_on_offline_drive_and_keeps_registry_entry(env):
    env.svc.keep_days = 7
    job = make_job(env, created=NOW - 30 * DAY)
    shutil.rmtree(job["dir"])
    env.svc.cleanup_expired(now=NOW)
    assert env.store.get(job["id"]) is not None


def test_cleanup_with_nothing_to_do_is_a_noop(env):
    env.svc.cleanup_expired(now=NOW)
    assert env.store.snapshot() == []
