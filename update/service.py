"""The "Обновить yt-dlp" button: update yt-dlp, then restart the server if nothing is downloading.

Layer: service. Exports: UpdateService, update_on_start().
UpdateService(jobs, pip_update, schedule_restart): update() refuses while downloads are queued
or running (Conflict), runs pip_update() -> (ok, text), raises Failed on a pip error, otherwise
calls schedule_restart() (the entry point wires it to a thread running update/restart.py).
update_on_start(pip_update) is the UPDATE_ON_START=1 step; main() calls it before yt_dlp is imported.
"""

import logging

from errors import Conflict, Failed

log = logging.getLogger("ytdl")


class UpdateService:
    def __init__(self, jobs, pip_update, schedule_restart):
        self.jobs = jobs
        self.pip_update = pip_update
        self.schedule_restart = schedule_restart

    def update(self) -> dict:
        if self.jobs.active_count():
            raise Conflict("Идут скачивания — обновите после их завершения")
        ok, txt = self.pip_update()
        log.info("manual yt-dlp update %s: %s", ok, txt)
        if not ok:
            raise Failed("Обновление не удалось: " + txt[-300:])
        self.schedule_restart()
        return {"ok": True, "output": txt, "restarting": True}


def update_on_start(pip_update) -> bool:
    """Update yt-dlp at start-up and log the result; a failure only logs (the old version keeps working)."""
    log.info("Updating yt-dlp on start...")
    ok, txt = pip_update()
    log.info("yt-dlp update %s: %s", "ok" if ok else "FAILED", txt.splitlines()[-1] if txt else "")
    return ok
