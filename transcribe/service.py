"""Send downloaded media to the Whisper server and track it until transcripts appear in the job folder.

Layer: service. Exports: TranscribeService, next_tr_state(), media_files(), MEDIA_EXT.
job["tr"] = {status: queued|running|done|error, progress, ahead (jobs ahead in the Whisper queue),
             wids: [Whisper job ids], files: [{name, size}] (transcripts in the job folder),
             error, note, started, finished}
TranscribeService(jobs, store, storage, client, formats): start(jid) from the API, poll_once()
from the background loop every 3 s. client is None when WHISPER_URL is empty (feature off).
next_tr_state() is pure: Whisper job states in, the new tr dict out.
Easy to break: a Whisper outage keeps the job waiting (note only); a 404 means Whisper lost the
job after its restart, so the user has to press the button again. Cancelling is not supported.
"""

import logging
import time
from pathlib import Path

from errors import Conflict, InvalidInput, UpstreamError
from jobs.state import job_dir, tr_active
from transcribe.whisper_error import WhisperError

log = logging.getLogger("ytdl")

MEDIA_EXT = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".mp3", ".m4a", ".opus", ".ogg", ".aac", ".wav", ".flac"}
LOST = "Задача пропала из Whisper (сервер перезапускался?) — нажмите «Распознать» ещё раз"


def media_files(job: dict) -> list:
    return [f["name"] for f in job.get("files") or [] if Path(f["name"]).suffix.lower() in MEDIA_EXT]


def next_tr_state(tr: dict, states: list, queue_list: list, file_entry, now: float) -> dict:
    """New tr dict from the Whisper job states; file_entry(path) -> {name, size} or None."""
    new = dict(tr, note=None)
    if not states:  # Whisper accepted nothing: all([]) would report "done" with no files
        new.update(
            status="error",
            progress=100,
            ahead=None,
            files=[],
            error="Whisper не создал задач распознавания",
            finished=now,
        )
        return new
    errors = [s.get("error") or "ошибка" for s in states if s["status"] == "error"]
    if all(s["status"] in ("done", "error") for s in states):
        files = [e for s in states for e in map(file_entry, s.get("outputs") or []) if e]
        new.update(
            status="error" if errors and not files else "done",
            progress=100,
            ahead=None,
            files=files,
            error="; ".join(errors)[:600] or None,
            finished=now,
        )
    elif any(s["status"] == "running" for s in states):
        new.update(
            status="running", ahead=None, progress=round(sum(s.get("progress") or 0 for s in states) / len(states))
        )
    else:
        created = [s["created"] for s in states if "created" in s]  # a lost (404) job has none
        first = min(created) if created else None
        new.update(
            status="queued",
            ahead=None
            if first is None
            else sum(
                1
                for q in queue_list
                if q["status"] in ("queued", "running") and q["created"] < first and q["id"] not in tr["wids"]
            ),
        )
    return new


class TranscribeService:
    def __init__(self, jobs, store, storage, client, formats: str = ""):
        self.jobs = jobs
        self.store = store
        self.storage = storage
        self.client = client
        self.formats = formats

    @property
    def enabled(self) -> bool:
        return self.client is not None

    def start(self, jid: str) -> dict:
        if not self.enabled:
            raise InvalidInput("Распознавание выключено (WHISPER_URL пуст)")
        job = self.jobs.get(jid)
        if job["status"] != "done":
            raise Conflict("Файл ещё не скачан")
        if tr_active(job) or not self.store.try_flag(job, "_tr_submitting"):
            raise Conflict("Уже распознаётся")
        try:
            self._submit_all(job)
        finally:
            self.store.clear_flag(job, "_tr_submitting")
        return job

    def _submit_all(self, job: dict) -> list:
        """Send every media file of the job to Whisper; runs while job["_tr_submitting"] is set."""
        self.jobs.check_folder(job)
        names = media_files(job)
        if not names:
            raise InvalidInput("Нет аудио или видео для распознавания")
        wids = []
        for name in names:
            try:
                wids += self.client.submit(str(job_dir(job) / name), str(job_dir(job)), self.formats)
            except WhisperError as e:
                raise UpstreamError(str(e)) from None
        self.store.update(
            job,
            tr={
                "status": "queued",
                "progress": 0,
                "ahead": None,
                "wids": wids,
                "files": [],
                "error": None,
                "note": None,
                "started": time.time(),
            },
        )
        self.storage.save_job(job)
        log.info("[%s] transcription queued in Whisper: %s", job["id"], ", ".join(wids))
        return wids

    def poll_once(self) -> None:
        """One round of the background loop: refresh every running transcription."""
        active = [j for j in self.store.snapshot() if tr_active(j)]
        if not active or not self.enabled:
            return
        queue_list = []
        if any(j["tr"]["status"] == "queued" for j in active):
            try:
                queue_list = self.client.list_jobs()
            except WhisperError:
                pass
        for job in active:
            try:
                self._poll_job(job, queue_list)
            except Exception:
                log.exception("[%s] transcription poll failed", job["id"])

    def _poll_job(self, job: dict, queue_list: list) -> None:
        tr = job["tr"]
        states = []
        for wid in tr["wids"]:
            try:
                states.append(self.client.get_job(wid))
            except WhisperError as e:
                if e.status == 404:
                    states.append({"status": "error", "error": LOST})
                else:
                    self.store.update(job, tr=dict(tr, note=str(e)))  # Whisper is down/restarting: keep waiting
                    return
        new = next_tr_state(tr, states, queue_list, self.storage.file_entry, time.time())
        if new["status"] in ("done", "error"):
            log.info(
                "[%s] transcription %s: %s",
                job["id"],
                new["status"],
                ", ".join(f["name"] for f in new["files"]) or new["error"],
            )
        self.store.update(job, tr=new)
        if new["status"] != tr["status"]:
            self.storage.save_job(job)
