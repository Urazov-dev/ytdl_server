"""Pure job rules (jobs/state.py): public view, active download and active transcription."""

import pytest

from jobs.state import ACTIVE, FINISHED, is_active, public, saved_job_problem, tr_active


def _job(**kw):
    base = {"id": "j1", "dir": r"D:\Storage\Ytdl\j1", "status": "done"}
    base.update(kw)
    return base


def test_public_drops_every_underscore_key_and_keeps_the_rest():
    job = _job(_cancel=True, _internal={"x": 1}, title="Видео")
    assert public(job) == {"id": "j1", "dir": r"D:\Storage\Ytdl\j1", "status": "done", "title": "Видео"}
    assert "_cancel" in job  # public() returns a copy, the job is untouched


def test_is_active_only_for_queued_and_running():
    assert set(ACTIVE) == {"queued", "running"}
    for s in ("queued", "running"):
        assert is_active(_job(status=s))
    for s in FINISHED:
        assert not is_active(_job(status=s))


def test_tr_active_handles_missing_none_and_empty_tr():
    assert tr_active(_job()) is False
    assert tr_active(_job(tr=None)) is False
    assert tr_active(_job(tr={})) is False
    assert tr_active(_job(tr={"status": "queued"})) is True
    assert tr_active(_job(tr={"status": "running"})) is True
    assert tr_active(_job(tr={"status": "done"})) is False
    assert tr_active(_job(tr={"status": "error"})) is False


_SAVED = {"id": "j1", "status": "done", "created": 1.0, "files": [{"name": "a.mp4", "size": 1}]}


def _without(key):
    return {k: v for k, v in _SAVED.items() if k != key}


@pytest.mark.parametrize(
    "job, usable",
    [
        (_SAVED, True),
        (_without("files"), True),  # files is optional
        ({**_SAVED, "tr": None}, True),
        ({**_SAVED, "tr": {"status": "done", "files": []}}, True),
        ([], False),  # not an object (a list, a string, null ...)
        ({**_SAVED, "id": ""}, False),
        (_without("id"), False),
        (_without("status"), False),
        (_without("created"), False),
        ({**_SAVED, "created": True}, False),  # bool is not a time
        ({**_SAVED, "files": ["a.mp4"]}, False),
        ({**_SAVED, "tr": "done"}, False),
        ({**_SAVED, "tr": {"status": "done", "files": [1]}}, False),
    ],
)
def test_saved_job_problem_accepts_only_usable_shapes(job, usable):
    # A bad job.json must be reported (not None) so Storage.read_saved skips it instead of crashing start-up.
    assert (saved_job_problem(job) is None) is usable
