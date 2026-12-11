"""Restart the server: start a detached copy of the entry script, then end this process.

Layer: adapter (OS process). Exports: restart_process(), start_restart().
restart_process(script, cwd) waits a second (so the HTTP answer reaches the browser), starts
`python <script>` with UPDATE_ON_START=0 detached from this process, then calls os._exit(0). start_restart(script, cwd, on_failure) runs it in a daemon thread and
calls on_failure() if it raises (the process keeps running, so the update button must work again).
Easy to break: the new process lives outside the Task Scheduler task (its status may show Ready);
ytdl_service.ps1 stop still finds it by the script name in its command line.
"""

import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

log = logging.getLogger("ytdl")

_DETACHED = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def restart_process(script: Path, cwd: Path, delay: float = 1.0) -> None:
    time.sleep(delay)
    log.info("Restarting server process...")
    env = dict(os.environ, UPDATE_ON_START="0")
    flags = _DETACHED if os.name == "nt" else 0
    subprocess.Popen([sys.executable, str(script)], cwd=str(cwd), env=env, creationflags=flags, close_fds=True)
    os._exit(0)


def start_restart(script: Path, cwd: Path, on_failure) -> None:
    def run():
        try:
            restart_process(script, cwd)
        except Exception:
            log.exception("Restart failed; the server keeps running the old code")
            on_failure()

    threading.Thread(target=run, daemon=True).start()
