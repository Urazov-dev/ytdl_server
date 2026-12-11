"""Periodic loop (runtime/periodic.py): an exception in one run must not stop the loop."""

import threading
import time

from runtime.periodic import start_periodic


def test_start_periodic_survives_errors():
    calls, stop = [], threading.Event()

    def fn():
        if len(calls) >= 3:
            stop.wait()  # park the daemon thread instead of spinning for the rest of the run
            return
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")

    start_periodic(fn, 0.01)
    end = time.time() + 5
    while len(calls) < 3 and time.time() < end:
        time.sleep(0.01)
    assert len(calls) >= 3
