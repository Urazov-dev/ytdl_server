"""Pure job rules (jobs/state.py): public view, active download and active transcription."""

from jobs.state import ACTIVE, FINISHED, is_active, public, tr_active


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
