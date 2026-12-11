"""Shared job registry (jobs/store.py): add/get/remove, warnings, one-shot flags, thread safety."""

import threading

from jobs.store import JobStore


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


def test_try_flag_is_set_once_and_cleared():
    store = JobStore()
    job = {"id": "j"}
    store.add(job)
    assert store.try_flag(job, "_k") is True
    assert store.try_flag(job, "_k") is False
    store.clear_flag(job, "_k")
    assert "_k" not in job and store.try_flag(job, "_k") is True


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


def test_modify_runs_the_check_and_change_atomically_and_returns_its_result():
    store = JobStore()
    job = {"id": "a", "status": "queued"}
    store.add(job)

    def start_if_queued(j):
        if j["status"] != "queued":
            return False
        j["status"] = "running"
        return True

    assert store.modify(job, start_if_queued) is True
    assert store.modify(job, start_if_queued) is False  # second caller sees the change
    assert job["status"] == "running"
