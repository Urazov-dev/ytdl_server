"""Job folders on disk: choose the storage root, write/read job.json, list and remove files.

Layer: adapter (file system). Exports: Storage, SKIP_EXT.
Storage(download_dir, fallback_dir): download_dir is used while its drive exists, else fallback_dir;
the choice is made for every new job (current_dir), so the server switches back when D: returns.
Every method swallows OSError where the old code did: a missing drive must not crash a request.
Easy to break: paths come from job["dir"] and saved names only; never join a name taken from a URL.
"""

import json
import logging
import shutil
from pathlib import Path

from jobs.state import job_dir, public, saved_job_problem

log = logging.getLogger("ytdl")

SKIP_EXT = {".part", ".ytdl", ".json", ".temp", ".tmp"}


class Storage:
    def __init__(self, download_dir: Path, fallback_dir: Path):
        self.download_dir = Path(download_dir)
        self.fallback_dir = Path(fallback_dir)

    def current_dir(self) -> Path:
        """DOWNLOAD_DIR if its drive is present, else FALLBACK_DIR (created when missing)."""
        try:
            if Path(self.download_dir.anchor or "/").exists():
                self.download_dir.mkdir(parents=True, exist_ok=True)
                return self.download_dir
        except OSError:
            pass
        self.fallback_dir.mkdir(parents=True, exist_ok=True)
        return self.fallback_dir

    def create_job_dir(self, jid: str) -> Path:
        d = self.current_dir() / jid
        d.mkdir(parents=True)
        return d

    def save_job(self, job: dict) -> None:
        try:
            (job_dir(job) / "job.json").write_text(json.dumps(public(job), ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def read_saved(self) -> list:
        """(folder, job dict) for every readable job.json in both roots; bad files are skipped with a log line."""
        dirs = []
        for root in (self.download_dir, self.fallback_dir):
            try:
                if root.is_dir():
                    dirs += list(root.iterdir())
            except OSError:
                pass
        found = []
        for d in dirs:
            f = d / "job.json"
            if not f.is_file():
                continue
            try:
                job = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            problem = saved_job_problem(job)
            if problem:
                log.warning("skipped %s: %s", f, problem)
                continue
            found.append((d, job))
        return found

    def list_files(self, folder: Path) -> list:
        """Finished files in a job folder as [{name, size}], without temp/part files and job.json."""
        if not folder.is_dir():
            return []
        files = []
        for p in sorted(folder.iterdir()):
            if p.is_file() and p.suffix.lower() not in SKIP_EXT and not p.name.endswith(".part"):
                files.append({"name": p.name, "size": p.stat().st_size})
        return files

    @staticmethod
    def file_entry(path) -> dict | None:
        """{name, size} of an existing file, else None."""
        p = Path(path)
        return {"name": p.name, "size": p.stat().st_size} if p.is_file() else None

    @staticmethod
    def is_dir(folder: Path) -> bool:
        return folder.is_dir()

    @staticmethod
    def is_file(path: Path) -> bool:
        return path.is_file()

    @staticmethod
    def remove_dir(folder: Path) -> None:
        shutil.rmtree(folder, ignore_errors=True)
