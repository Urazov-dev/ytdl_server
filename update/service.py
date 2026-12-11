"""The "Обновить yt-dlp" button: update yt-dlp, then restart the server if nothing is downloading.

Layer: service. Exports: UpdateService, update_on_start().
UpdateService(jobs, pip_update, schedule_restart): update() refuses while downloads are queued
or running (Conflict), runs pip_update() -> (ok, text), raises Failed on a pip error, otherwise
calls schedule_restart(on_failure) (the entry point wires it to update/restart.py start_restart).
One update at a time: a second click while pip runs, or after the restart is scheduled, is a Conflict;
if the restart fails, on_failure frees the button again.
update_on_start(pip_update) is the UPDATE_ON_START=1 step; main() calls it before yt_dlp is imported.
"""

import logging
import threading

from errors import Conflict, Failed

log = logging.getLogger("ytdl")


class UpdateService:
    def __init__(self, jobs, pip_update, schedule_restart):
        self.jobs = jobs
        self.pip_update = pip_update
        self.schedule_restart = schedule_restart
        self._busy = threading.Lock()  # held while pip runs; kept after success until the process exits

    def update(self) -> dict:
        if not self._busy.acquire(blocking=False):
            raise Conflict("Обновление уже идёт")
        try:
            result = self._update()
        except BaseException:
            self._busy.release()
            raise
        return result

    def _restart_failed(self) -> None:
        self._busy.release()

    def _update(self) -> dict:
        if self.jobs.active_count():
            raise Conflict("Идут скачивания — обновите после их завершения")
        ok, txt = self.pip_update()
        log.info("manual yt-dlp update %s: %s", ok, txt)
        if not ok:
            raise Failed("Обновление не удалось: " + txt[-300:])
        self.schedule_restart(self._restart_failed)
        return {"ok": True, "output": txt, "restarting": True}


def update_on_start(pip_update) -> bool:
    """Update yt-dlp at start-up and log the result; a failure only logs (the old version keeps working)."""
    log.info("Updating yt-dlp on start...")
    ok, txt = pip_update()
    log.info("yt-dlp update %s: %s", "ok" if ok else "FAILED", txt.splitlines()[-1] if txt else "")
    return ok
