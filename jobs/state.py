"""Pure rules about one job dict: what is public, whether it is busy, where its folder is.

Layer: domain (no I/O). Exports: ACTIVE, FINISHED, public(), is_active(), tr_active(), job_dir().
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
