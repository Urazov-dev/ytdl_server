"""Pure rules about one job dict: what is public, whether it is busy, where its folder is.

Layer: domain (no I/O). Exports: ACTIVE, FINISHED, public(), is_active(), tr_active(), job_dir(),
saved_job_problem() (shape check of a job.json read back after a restart).
A job is a plain dict: id, dir, url, quality, status, phase, percent, title, files, created, ...
Keys starting with "_" (like "_cancel") are internal: public() drops them from API answers and job.json.
job["tr"] holds the transcription state, see transcribe/service.py.
"""

from pathlib import Path

ACTIVE = ("queued", "running")
FINISHED = ("done", "error", "cancelled")


def public(job: dict) -> dict:
    return {k: v for k, v in job.items() if not k.startswith("_")}


def is_active(job: dict) -> bool:
    return job["status"] in ACTIVE


def tr_active(job: dict) -> bool:
    """True while Whisper still works on (and needs) the job's files."""
    return (job.get("tr") or {}).get("status") in ACTIVE


def job_dir(job: dict) -> Path:
    return Path(job["dir"])


def _file_list_problem(entries, where: str):
    if not isinstance(entries, list) or not all(isinstance(x, dict) for x in entries):
        return f"{where} is not a list of objects"
    return None


def saved_job_problem(job) -> str | None:
    """Why a job read from job.json cannot be loaded, or None when its shape is usable.

    Checks only what the server indexes without .get(): id, status, created, files and tr.
    """
    if not isinstance(job, dict):
        return "not an object"
    if not isinstance(job.get("id"), str) or not job["id"]:
        return "no id"
    if not isinstance(job.get("status"), str):
        return "no status"
    created = job.get("created")
    if isinstance(created, bool) or not isinstance(created, (int, float)):
        return "no created time"
    if "files" in job and (problem := _file_list_problem(job["files"], "files")):
        return problem
    tr = job.get("tr")
    if tr is not None:
        if not isinstance(tr, dict) or not isinstance(tr.get("status"), str):
            return "bad tr"
        if "files" in tr and (problem := _file_list_problem(tr["files"], "tr.files")):
            return problem
    return None
