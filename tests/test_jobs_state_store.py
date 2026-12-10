"""Pure job rules (jobs/state.py) and the shared registry (jobs/store.py), including thread safety."""
import threading
from pathlib import Path

from jobs.state import ACTIVE, FINISHED, is_active, job_dir, public, tr_active
from jobs.store import JobStore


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


def test_job_dir_accepts_windows_path_with_spaces_and_cyrillic():
    job = _job(dir=r"D:\My Storage\Ytdl\Видео 1")
    assert job_dir(job) == Path(r"D:\My Storage\Ytdl\Видео 1")


def test_store_add_get_remove_and_missing_keys(tmp_path):
    store = JobStore()
    assert store.get("nope") is None
    store.remove("nope")  # no error on a missing id
    store.add({"id": "a", "status": "queued"})
    assert store.get("a")["status"] == "queued"
    store.remove("a")
    assert store.get("a") is None


def test_store_hands_out_the_same_dict_by_reference():
    store = JobStore()
    job = {"id": "a", "status": "queued"}
    store.add(job)
    assert store.get("a") is job
    store.update(job, status="running")
    assert job["status"] == "running"


def test_store_list_public_hides_internal_keys():
    store = JobStore()
    store.add({"id": "a", "status": "queued", "_cancel": True})
    assert store.list_public() == [{"id": "a", "status": "queued"}]


def test_add_warning_limits_count_and_dedupes():
    store = JobStore()
    job = {"id": "a"}
    store.add(job)
    for _ in range(3):
        store.add_warning(job, "same")
    assert job["warnings"] == ["same"]
    for i in range(10):
        store.add_warning(job, f"w{i}")
    assert len(job["warnings"]) == 5
    assert job["warnings"][0] == "same"


def test_add_warning_custom_limit_of_zero_keeps_nothing():
    store = JobStore()
    job = {"id": "a"}
    store.add_warning(job, "x", limit=0)
    assert job["warnings"] == []


def test_store_is_safe_under_concurrent_adds_and_warnings():
    store = JobStore()
    job = {"id": "shared"}
    store.add(job)

    def add_many(prefix):
        for i in range(200):
            store.add({"id": f"{prefix}-{i}", "status": "queued"})
            store.add_warning(job, f"{prefix}-{i}")

    threads = [threading.Thread(target=add_many, args=(f"t{n}",)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(store.snapshot()) == 1 + 8 * 200
    assert len(job["warnings"]) == 5  # the limit holds under contention
