"""Run a function in a daemon thread every N seconds, logging (not dying on) its errors.

Layer: adapter (threads). Exports: start_periodic().
start_periodic(fn, interval, first_delay=0) sleeps first_delay, then calls fn and sleeps interval, forever.
The entry point uses it for the cleanup loop (1 h) and the transcription poll (3 s).
"""
import logging
import threading
import time

log = logging.getLogger("ytdl")


def start_periodic(fn, interval: float, first_delay: float = 0) -> threading.Thread:
    def loop():
        time.sleep(first_delay)
        while True:
            try:
                fn()
            except Exception:  # noqa: BLE001
                log.exception("background loop %s failed", getattr(fn, "__name__", fn))
            time.sleep(interval)

    t = threading.Thread(target=loop, daemon=True)
    t.start()
    return t
