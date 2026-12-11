"""Job lifecycle: create, list, find files, delete/cancel, restore after a restart, expire old jobs.

Layer: service. Exports: JobService.
JobService(store, storage, submit, keep_days, qualities) - submit(job) hands a new job to the download
worker pool (wired by the entry point). File access goes through Storage; errors are
errors.ServiceError subclasses with the page text (Russian).
Easy to break: file indexes come from the URL - only index into job["files"] / tr["files"],
never build a path from user input; cleanup must skip jobs Whisper still reads (tr_active)
and folders on an offline drive.
"""

import logging
import time
import uuid
from pathlib import Path

from errors import InvalidInput, NotFound, Unavailable
from jobs.state import FINISHED, is_active, job_dir, public, tr_active

log = logging.getLogger("ytdl")


def _cancel_if_active(job: dict) -> str | None:
    """Mark an active job cancelled (a queued one is finished at once); return its status before, else None."""
    if not is_active(job):
        return None
    was = job["status"]
    job["_cancel"] = True
    if was == "queued":
        job.update(status="cancelled", phase="Отменено")
    return was


def _new_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]


class JobService:
    def __init__(self, store, storage, submit, keep_days: float, qualities):
        self.store = store
        self.storage = storage
        self.submit = submit
        self.keep_days = keep_days
        if not qualities:
            raise ValueError("JobService needs the accepted quality keys")
        self.qualities = qualities  # accepted quality keys (download/presets.QUALITY, wired by build_app)

    # ---- create / read
    def create(self, url: str, quality: str) -> dict:
        url = url.strip()
        if not url.lower().startswith(("http://", "https://")):
            raise InvalidInput("Нужна ссылка, начинающаяся с http:// или https://")
        if quality not in self.qualities:
            raise InvalidInput(f"Неизвестное качество: {quality}")
        jid = _new_id()
        d = self.storage.create_job_dir(jid)
        job = {
            "id": jid,
            "dir": str(d),
            "url": url,
            "quality": quality,
            "status": "queued",
            "phase": "В очереди",
            "percent": None,
            "title": None,
            "files": [],
            "created": time.time(),
        }
        self.store.add(job)
        self.storage.save_job(job)
        self.submit(job)
        return public(job)

    def list_public(self) -> list:
        return sorted(self.store.list_public(), key=lambda j: j["created"], reverse=True)

    def get(self, jid: str) -> dict:
        job = self.store.get(jid)
        if not job:
            raise NotFound("Задача не найдена")
        return job

    def active_count(self) -> int:
        return sum(is_active(j) for j in self.store.snapshot())

    def check_folder(self, job: dict) -> None:
        if not self.storage.is_dir(job_dir(job)):
            raise Unavailable(f"Папка недоступна (диск отключён?): {job_dir(job)}")

    def file_path(self, jid: str, n: int):
        """(path, name) of downloaded file n."""
        job = self.get(jid)
        files = job.get("files") or []
        if n < 0 or n >= len(files):
            raise NotFound("Файл не найден")
        path = job_dir(job) / files[n]["name"]
        self.check_folder(job)
        if not self.storage.is_file(path):
            raise NotFound("Файл удалён")
        return path, files[n]["name"]

    def transcript_path(self, jid: str, n: int):
        """(path, name) of transcript file n."""
        job = self.get(jid)
        files = (job.get("tr") or {}).get("files") or []
        if n < 0 or n >= len(files):
            raise NotFound("Файл не найден")
        path = job_dir(job) / files[n]["name"]
        if not self.storage.is_file(path):
            raise NotFound("Файл удалён")
        return path, files[n]["name"]

    # ---- delete / cancel
    def delete(self, jid: str) -> dict:
        job = self.get(jid)
        # Check and cancel in one step: the worker may switch queued -> running at the same moment.
        was = self.store.modify(job, _cancel_if_active)
        if was is not None:
            if was == "queued":
                self.storage.remove_dir(job_dir(job))
            return {"ok": True, "cancelled": True}
        self.storage.remove_dir(job_dir(job))
        self.store.remove(jid)
        return {"ok": True}

    # ---- start-up and housekeeping
    def restore_saved(self) -> None:
        """Load job.json files; downloads cut by the restart become errors, missing files are dropped."""
        for d, job in self.storage.read_saved():
            job["dir"] = str(d)
            if job.get("status") in ("queued", "running"):
                job.update(status="error", error="Сервер был перезапущен во время скачивания")
            job["files"] = self._existing(d, job.get("files", []))
            tr = job.get("tr")
            if tr:
                tr["files"] = self._existing(d, tr.get("files", []))
            self.store.add(job)

    def _existing(self, folder, entries: list) -> list:
        """Entries whose name is a plain file name (no folder part) of a file that exists in folder."""
        return [
            x
            for x in entries
            if isinstance(x.get("name"), str)
            and x["name"] == Path(x["name"]).name
            and x["name"] not in ("", ".", "..")
            and self.storage.is_file(folder / x["name"])
        ]

    def cleanup_expired(self, now: float | None = None) -> None:
        """Remove finished jobs older than keep_days (0 = keep forever)."""
        if self.keep_days <= 0:
            return
        cutoff = (time.time() if now is None else now) - self.keep_days * 86400
        for job in self.store.snapshot():
            if (
                job["status"] in FINISHED
                and job.get("created", 0) < cutoff
                and not tr_active(job)  # Whisper still needs the file
                and self.storage.is_dir(job_dir(job))
            ):  # skip if the drive is offline
                self.storage.remove_dir(job_dir(job))
                self.store.remove(job["id"])
                log.info("[%s] removed (older than %s days)", job["id"], self.keep_days)
