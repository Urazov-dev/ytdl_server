"""Run one download job: phases and progress shown on the page, result files, error text.

Layer: service. Exports: run_job(), progress_fields(), clean_error().
run_job(job, store, storage, downloader) is what the worker pool executes for each job; it
changes the job only through store.update / modify / add_warning and saves job.json at the end.
progress_fields() and clean_error() are pure and carry the page texts (Russian).
Easy to break: a cancelled job's folder is removed here; the cancel flag is job["_cancel"],
set by jobs/service.py delete(). It is read once more, under the lock, when the end is written:
delete() has already told the page "cancelled", so "done" or "error" must not come after it.
"""

import logging
import time
from pathlib import Path

from download.cancelled import Cancelled

log = logging.getLogger("ytdl")


def progress_fields(d: dict, known_title) -> dict | None:
    """Job fields for one yt-dlp progress event, or None when it changes nothing."""
    info = d.get("info_dict") or {}
    if d["status"] == "downloading":
        total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
        done = d.get("downloaded_bytes") or 0
        stream = "звук" if info.get("vcodec") == "none" else ("видео" if info.get("acodec") == "none" else "файл")
        item = ""
        if info.get("playlist_index") and info.get("n_entries"):
            item = f" {info['playlist_index']}/{info['n_entries']}"
        return {
            "status": "running",
            "phase": f"Скачивание: {stream}{item}",
            "percent": round(done * 100 / total, 1) if total else None,
            "speed": d.get("speed"),
            "eta": d.get("eta"),
            "title": known_title or info.get("title"),
        }
    if d["status"] == "finished":
        return {"percent": 100, "speed": None, "eta": None}
    return None


def clean_error(e: Exception) -> str:
    """yt-dlp error text without colour codes, the "ERROR: " prefix and the bug-report tail."""
    msg = str(e).replace("\x1b[0;31m", "").replace("\x1b[0m", "")
    msg = msg.removeprefix("ERROR: ")
    return msg.split("; please report this issue")[0]


class _JobEvents:
    """Callbacks from the yt-dlp adapter, turned into job updates."""

    def __init__(self, job, store):
        self.job = job
        self.store = store

    def should_cancel(self):
        return bool(self.job.get("_cancel"))

    def on_info(self, info):
        self.store.update(
            self.job,
            title=info.get("title") or info.get("id"),
            thumbnail=info.get("thumbnail"),
            extractor=info.get("extractor_key"),
            duration=info.get("duration"),
        )

    def on_progress(self, d):
        fields = progress_fields(d, self.job.get("title"))
        if fields:
            self.store.update(self.job, **fields)

    def on_postprocess(self, d):
        if d["status"] == "started":
            self.store.update(self.job, phase="Обработка ffmpeg", percent=None)

    def on_ffmpeg(self):
        self.store.update(self.job, phase="Обработка ffmpeg")

    def on_warning(self, msg):
        log.warning("[%s] %s", self.job["id"], msg)
        self.store.add_warning(self.job, msg)

    def on_error(self, msg):
        log.error("[%s] %s", self.job["id"], msg)


def _start_unless_cancelled(job: dict) -> bool:
    """queued -> running unless delete() already cancelled it (run under the store lock)."""
    if job.get("_cancel"):
        return False
    job.update(status="running", phase="Получение информации", started=time.time())
    return True


def _end(job: dict, fields: dict) -> bool:
    """Write the end of a run; False when delete() cancelled it before (run under the store lock)."""
    if job.get("_cancel"):
        return False
    job.update(fields)
    return True


def _files_left(storage, folder: Path) -> list:
    """What a failed run left behind; the drive itself may be the thing that failed."""
    try:
        return storage.list_files(folder)
    except OSError as e:
        log.warning("cannot list %s: %s", folder, e)
        return []


def run_job(job, store, storage, downloader) -> None:
    if not store.modify(job, _start_unless_cancelled):
        return
    jid = job["id"]
    folder = Path(job["dir"])
    log.info("[%s] start %s (%s)", jid, job["url"], job["quality"])
    try:
        downloader.download(job["url"], folder, job["quality"], _JobEvents(job, store))
        files = storage.list_files(folder)
        if not files:
            raise RuntimeError("Файл не появился после скачивания")
        done = {"status": "done", "phase": "Готово", "percent": 100, "files": files, "finished": time.time()}
        if not store.modify(job, lambda j: _end(j, done)):
            raise Cancelled
        log.info("[%s] done: %s", jid, ", ".join(f["name"] for f in files))
    except Cancelled:
        store.update(job, status="cancelled", phase="Отменено")
        log.info("[%s] cancelled", jid)
    except Exception as e:  # noqa: BLE001
        msg = clean_error(e)
        failed = {"status": "error", "phase": "Ошибка", "error": msg[:600], "files": _files_left(storage, folder)}
        if store.modify(job, lambda j: _end(j, failed)):
            log.error("[%s] failed: %s", jid, msg)
        else:
            store.update(job, status="cancelled", phase="Отменено")
            log.info("[%s] cancelled", jid)
    finally:
        storage.save_job(job)
        if job["status"] == "cancelled":
            storage.remove_dir(folder)
