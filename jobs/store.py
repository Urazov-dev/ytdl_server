"""The in-memory job registry shared by request handlers, download workers and background loops.

Layer: shared state. Exports: JobStore.
JobStore owns the dict of jobs and its lock; nothing else touches them. Job dicts are handed
out by reference, so every change to a job goes through update() / add_warning() / try_flag() / modify()
(under the lock); modify(job, fn) runs a caller's check-then-change rule atomically.
Easy to break: reading a job's fields without the lock is fine (single key reads), but
read-modify-write of a job must use a method here.
"""

import threading

from jobs.state import public


class JobStore:
    def __init__(self):
        self._jobs: dict[str, dict] = {}
        self._lock = threading.Lock()

    def add(self, job: dict) -> None:
        with self._lock:
            self._jobs[job["id"]] = job

    def get(self, jid: str):
        with self._lock:
            return self._jobs.get(jid)

    def remove(self, jid: str) -> None:
        with self._lock:
            self._jobs.pop(jid, None)

    def snapshot(self) -> list:
        """The job dicts (by reference) at this moment."""
        with self._lock:
            return list(self._jobs.values())

    def list_public(self) -> list:
        with self._lock:
            return [public(j) for j in self._jobs.values()]

    def update(self, job: dict, **fields) -> None:
        with self._lock:
            job.update(fields)

    def modify(self, job: dict, fn):
        """Run fn(job) under the lock and return its result: one atomic read-modify-write.

        fn must be quick and must not call other JobStore methods (the lock is not re-entrant).
        """
        with self._lock:
            return fn(job)

    def try_flag(self, job: dict, key: str) -> bool:
        """Set job[key] = True unless it is already set; True when this call set it."""
        with self._lock:
            if job.get(key):
                return False
            job[key] = True
            return True

    def clear_flag(self, job: dict, key: str) -> None:
        with self._lock:
            job.pop(key, None)

    def add_warning(self, job: dict, msg: str, limit: int = 5) -> None:
        with self._lock:
            w = job.setdefault("warnings", [])
            if len(w) < limit and msg not in w:
                w.append(msg)
