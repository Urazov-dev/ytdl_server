"""Download runner and pure helpers (download/service.py) with a fake downloader; no yt-dlp, no network."""

import json
from pathlib import Path

import pytest
from helpers import assert_not_imported

from download.presets import QUALITY
from download.service import clean_error, progress_fields, run_job
from download.ytdlp_adapter import Cancelled
from jobs.service import JobService
from jobs.storage import Storage
from jobs.store import JobStore


class FakeDownloader:
    """download(url, out_dir, quality, events) -> action(out_dir, events) does the work."""

    def __init__(self, action=None):
        self.action = action or (lambda out_dir, events: None)
        self.calls = []

    def download(self, url, out_dir, quality, events):
        self.calls.append((url, Path(out_dir), quality))
        self.action(Path(out_dir), events)


@pytest.fixture
def env(tmp_path):
    store = JobStore()
    storage = Storage(tmp_path / "storage", tmp_path / "fallback")
    return store, storage


def _job(store, storage, **kw):
    jid = kw.pop("id", "job-1")
    d = storage.create_job_dir(jid)
    job = {
        "id": jid,
        "dir": str(d),
        "url": "https://example.com/v",
        "quality": "compat",
        "status": "queued",
        "phase": "В очереди",
        "percent": None,
        "files": [],
        "created": 1.0,
    }
    job.update(kw)
    store.add(job)
    return job


def _saved(job):
    p = Path(job["dir"]) / "job.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


# ---- run_job: outcomes
def test_successful_run_lists_media_and_skips_temp_files(env):
    store, storage = env

    def action(out_dir, events):
        (out_dir / "Видео [ab].mp4").write_bytes(b"12345")
        (out_dir / "Видео [ab].mp4.part").write_bytes(b"x")
        (out_dir / "Видео [ab].info.json").write_text("{}", encoding="utf-8")

    job = _job(store, storage)
    run_job(job, store, storage, FakeDownloader(action))
    assert job["status"] == "done"
    assert job["phase"] == "Готово" and job["percent"] == 100
    assert job["files"] == [{"name": "Видео [ab].mp4", "size": 5}]
    assert "finished" in job and "started" in job
    assert _saved(job)["status"] == "done"


def test_no_file_after_download_is_error_with_empty_files(env):
    store, storage = env
    job = _job(store, storage)
    run_job(job, store, storage, FakeDownloader())
    assert job["status"] == "error"
    assert job["error"] == "Файл не появился после скачивания"
    assert job["phase"] == "Ошибка"
    assert job["files"] == []
    assert _saved(job)["status"] == "error"


def test_cancelled_run_removes_the_job_folder(env):
    store, storage = env

    def action(out_dir, events):
        (out_dir / "half.mp4.part").write_bytes(b"x")
        raise Cancelled()

    job = _job(store, storage)
    folder = Path(job["dir"])
    run_job(job, store, storage, FakeDownloader(action))
    assert job["status"] == "cancelled" and job["phase"] == "Отменено"
    assert not folder.exists()


def test_cancel_flag_seen_inside_download_is_reported_by_events(env):
    store, storage = env
    seen = []

    def action(out_dir, events):
        job["_cancel"] = True  # delete() sets this from another thread
        seen.append(events.should_cancel())
        raise Cancelled()

    job = _job(store, storage)
    run_job(job, store, storage, FakeDownloader(action))
    assert seen == [True]
    assert job["status"] == "cancelled"


def test_cancel_set_before_start_returns_without_touching_job_or_downloader(env):
    store, storage = env
    dl = FakeDownloader()
    job = _job(store, storage, _cancel=True)
    run_job(job, store, storage, dl)
    assert dl.calls == []
    assert job["status"] == "queued"  # delete() already marked it cancelled for queued jobs


def test_error_text_is_cleaned_and_partial_files_are_listed(env):
    store, storage = env
    raw = (
        "\x1b[0;31mERROR: \x1b[0m[youtube] abc: Video unavailable\x1b[0m; "
        "please report this issue on https://github.com/yt-dlp/yt-dlp"
    )

    def action(out_dir, events):
        (out_dir / "partial.mp4").write_bytes(b"abc")
        raise RuntimeError(raw)

    job = _job(store, storage)
    run_job(job, store, storage, FakeDownloader(action))
    assert job["status"] == "error"
    assert job["error"] == "[youtube] abc: Video unavailable"
    assert job["files"] == [{"name": "partial.mp4", "size": 3}]


def test_error_text_is_capped_at_600_chars(env):
    store, storage = env

    def action(out_dir, events):
        raise RuntimeError("Е" * 2000)  # Cyrillic: length is in characters, not bytes

    job = _job(store, storage)
    run_job(job, store, storage, FakeDownloader(action))
    assert len(job["error"]) == 600


def test_run_passes_url_folder_and_quality_to_downloader(env):
    store, storage = env
    dl = FakeDownloader()
    job = _job(store, storage, quality="mp3", url="https://example.com/a b?x=1")
    run_job(job, store, storage, dl)
    url, out_dir, quality = dl.calls[0]
    assert url == "https://example.com/a b?x=1"
    assert out_dir == Path(job["dir"]) and quality == "mp3"


# ---- run_job: events from the adapter
def test_on_info_sets_title_fallback_to_id_and_metadata(env):
    store, storage = env

    def action(out_dir, events):
        events.on_info({"id": "xyz", "title": None, "thumbnail": "t.jpg", "extractor_key": "Youtube", "duration": 12})

    job = _job(store, storage)
    run_job(job, store, storage, FakeDownloader(action))
    assert job["title"] == "xyz"
    assert (job["thumbnail"], job["extractor"], job["duration"]) == ("t.jpg", "Youtube", 12)


def test_progress_and_postprocess_events_update_phase(env):
    store, storage = env

    seen = []

    def action(out_dir, events):
        # Asserts inside the action would be swallowed by run_job (it catches Exception), so record instead.
        events.on_progress(
            {
                "status": "downloading",
                "downloaded_bytes": 50,
                "total_bytes": 200,
                "speed": 1.0,
                "eta": 3,
                "info_dict": {"vcodec": "none", "title": "T"},
            }
        )
        seen.append((job["phase"], job["percent"]))
        events.on_postprocess({"status": "started"})
        seen.append((job["phase"], job["percent"]))
        events.on_ffmpeg()
        seen.append(job["phase"])

    job = _job(store, storage)
    run_job(job, store, storage, FakeDownloader(action))
    assert seen == [("Скачивание: звук", 25.0), ("Обработка ffmpeg", None), "Обработка ffmpeg"]


def test_warnings_are_deduplicated_and_capped(env):
    store, storage = env

    def action(out_dir, events):
        for _ in range(3):
            events.on_warning("same")
        for i in range(9):
            events.on_warning(f"w{i}")

    job = _job(store, storage)
    run_job(job, store, storage, FakeDownloader(action))
    assert len(job["warnings"]) == 5
    assert job["warnings"].count("same") == 1


def test_on_error_is_only_logged_not_stored(env):
    store, storage = env

    def action(out_dir, events):
        events.on_error("ERROR: boom")

    job = _job(store, storage)
    run_job(job, store, storage, FakeDownloader(action))
    assert "warnings" not in job
    assert job["error"] == "Файл не появился после скачивания"  # the error only comes from "no files"


# ---- pure helpers
def test_progress_fields_none_for_unknown_status():
    assert progress_fields({"status": "error"}, None) is None
    assert progress_fields({"status": "started"}, None) is None


@pytest.mark.parametrize(
    "d, percent",
    [
        ({"downloaded_bytes": 30, "total_bytes": None, "total_bytes_estimate": 60}, 50.0),  # estimate used
        ({"downloaded_bytes": 30}, None),  # no total at all
        ({"downloaded_bytes": 30, "total_bytes": 0}, None),  # no division by zero
        ({"downloaded_bytes": 1, "total_bytes": 2}, 50.0),  # no info_dict
    ],
)
def test_progress_fields_percent(d, percent):
    f = progress_fields({"status": "downloading", **d}, None)
    assert f["percent"] == percent and f["phase"] == "Скачивание: файл"


def test_progress_fields_stream_labels():
    def label(info):
        return progress_fields({"status": "downloading", "info_dict": info}, None)["phase"]

    assert label({"vcodec": "none", "acodec": "mp4a"}) == "Скачивание: звук"
    assert label({"acodec": "none", "vcodec": "avc1"}) == "Скачивание: видео"
    assert label({"vcodec": "avc1", "acodec": "mp4a"}) == "Скачивание: файл"
    assert label({}) == "Скачивание: файл"


def test_progress_fields_playlist_item_suffix_only_when_both_known():
    def phase(info):
        return progress_fields({"status": "downloading", "info_dict": info}, None)["phase"]

    assert phase({"playlist_index": 2, "n_entries": 5}) == "Скачивание: файл 2/5"
    assert phase({"playlist_index": 0, "n_entries": 5}) == "Скачивание: файл"  # 0 is falsy
    assert phase({"playlist_index": 2}) == "Скачивание: файл"


def test_progress_fields_title_prefers_known_title_then_info():
    d = {"status": "downloading", "info_dict": {"title": "from info"}}
    assert progress_fields(d, "known")["title"] == "known"
    assert progress_fields(d, None)["title"] == "from info"


def test_progress_fields_finished_sets_100_and_clears_speed():
    assert progress_fields({"status": "finished"}, None) == {"percent": 100, "speed": None, "eta": None}


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("ERROR: plain message", "plain message"),
        ("no prefix here", "no prefix here"),
        ("\x1b[0;31mERROR: \x1b[0mcoloured", "coloured"),
        ("ERROR: x; please report this issue on github", "x"),
        ("mid ERROR: stays", "mid ERROR: stays"),
        ("", ""),
        ("ERROR: Видео недоступно ✨", "Видео недоступно ✨"),
    ],
)
def test_clean_error_strips_prefix_colours_and_report_tail(raw, expected):
    assert clean_error(RuntimeError(raw)) == expected


def test_service_does_not_import_yt_dlp():
    # Layer rule: the service gets its dependencies from build_app, it never loads yt-dlp itself.
    assert_not_imported("download.service", "yt_dlp")


# ---- delete vs worker start (regression: both used to check and write without one lock)
def test_run_job_does_not_start_a_job_that_delete_already_cancelled(env):
    store, storage = env
    job = _job(store, storage)  # queued, as the worker pool finds it
    JobService(store, storage, lambda j: None, keep_days=7, qualities=QUALITY).delete(job["id"])
    dl = FakeDownloader()
    run_job(job, store, storage, dl)
    assert dl.calls == []
    assert job["status"] == "cancelled" and job["_cancel"] is True


@pytest.mark.parametrize("fails", [False, True])
def test_cancel_after_the_last_check_of_the_downloader_still_wins(env, caplog, fails):
    """delete() answers "cancelled" while the last file is written: the run must not end as done or error."""
    store, storage = env
    job = _job(store, storage)
    service = JobService(store, storage, submit=lambda job: None, keep_days=0, qualities=QUALITY)

    def action(out_dir, events):
        (out_dir / "a.mp4").write_bytes(b"x")
        assert service.delete(job["id"]) == {"ok": True, "cancelled": True}
        if fails:
            raise RuntimeError("the connection was cut")

    run_job(job, store, storage, FakeDownloader(action))

    assert (job["status"], job["phase"]) == ("cancelled", "Отменено")
    assert "error" not in job
    assert not [record for record in caplog.records if record.levelname == "ERROR"]
    assert not Path(job["dir"]).exists()


def test_a_drive_that_is_gone_ends_the_job_as_error_with_the_first_reason(env, monkeypatch):
    """Risk: listing the folder fails too, and the job stays "running" until the next restart."""
    store, storage = env
    job = _job(store, storage)

    def gone(folder):
        raise OSError("the device is not ready")

    def action(out_dir, events):
        monkeypatch.setattr(storage, "list_files", gone)
        raise RuntimeError("cannot write")

    run_job(job, store, storage, FakeDownloader(action))
    assert (job["status"], job["error"], job["files"]) == ("error", "cannot write", [])
