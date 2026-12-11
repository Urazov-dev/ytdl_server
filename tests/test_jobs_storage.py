"""Storage adapter (jobs/storage.py) on temp folders: root choice, job.json round trip, file listing."""

import json
import os
import string

import pytest

from jobs.storage import SKIP_EXT, Storage


def _drive_letter_free():
    """A drive letter that is not mounted, or None (then the drive-missing test is skipped)."""
    if os.name != "nt":
        return None
    for letter in string.ascii_uppercase[::-1]:
        if not os.path.exists(f"{letter}:\\"):
            return letter
    return None


def test_current_dir_uses_download_dir_when_its_root_exists(tmp_path):
    st = Storage(tmp_path / "storage", tmp_path / "fallback")
    assert st.current_dir() == tmp_path / "storage"
    assert (tmp_path / "storage").is_dir()
    assert not (tmp_path / "fallback").exists()


def test_current_dir_falls_back_when_download_root_is_unmounted(tmp_path):
    letter = _drive_letter_free()
    if letter is None:
        pytest.skip("no free drive letter to simulate a disconnected disk")
    st = Storage(f"{letter}:\\Ytdl", tmp_path / "fallback")
    assert st.current_dir() == tmp_path / "fallback"
    assert (tmp_path / "fallback").is_dir()


def test_current_dir_falls_back_when_download_dir_cannot_be_created(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a folder")
    st = Storage(blocker / "sub", tmp_path / "fallback")  # mkdir fails with an OSError
    assert st.current_dir() == tmp_path / "fallback"


def test_create_job_dir_makes_folder_under_current_root(tmp_path):
    st = Storage(tmp_path / "storage", tmp_path / "fallback")
    d = st.create_job_dir("20260101-000000-abc123")
    assert d == tmp_path / "storage" / "20260101-000000-abc123"
    assert d.is_dir()


def test_create_job_dir_twice_with_same_id_fails(tmp_path):
    st = Storage(tmp_path / "storage", tmp_path / "fallback")
    st.create_job_dir("same")
    with pytest.raises(FileExistsError):
        st.create_job_dir("same")


def test_save_job_writes_public_fields_only_with_cyrillic_kept(tmp_path):
    st = Storage(tmp_path, tmp_path / "fallback")
    d = tmp_path / "j"
    d.mkdir()
    job = {"id": "j", "dir": str(d), "title": "Видео ✨ 🎬", "_cancel": True}
    st.save_job(job)
    raw = (d / "job.json").read_text(encoding="utf-8")
    assert "Видео ✨ 🎬" in raw  # ensure_ascii=False
    data = json.loads(raw)
    assert "_cancel" not in data


def test_save_job_into_missing_folder_is_silent(tmp_path):
    st = Storage(tmp_path, tmp_path / "fallback")
    st.save_job({"id": "j", "dir": str(tmp_path / "gone")})  # no exception


def test_read_saved_scans_both_roots_and_skips_bad_entries(tmp_path):
    dl, fb = tmp_path / "storage", tmp_path / "fallback"
    good1, good2 = dl / "a", fb / "b"
    for d in (good1, good2, dl / "no-json", dl / "broken", fb / "bad-utf8"):
        d.mkdir(parents=True)
    (good1 / "job.json").write_text(json.dumps({"id": "a", "status": "done", "created": 1.0}), encoding="utf-8")
    (good2 / "job.json").write_text(json.dumps({"id": "b", "status": "done", "created": 1.0}), encoding="utf-8")
    (dl / "broken" / "job.json").write_text("{not json", encoding="utf-8")
    (fb / "bad-utf8" / "job.json").write_bytes(b"\xff\xfe\x00bad")
    (dl / "stray.txt").write_text("not a folder")
    (dl / "list-shape").mkdir()
    (dl / "list-shape" / "job.json").write_text("[1, 2]", encoding="utf-8")  # valid JSON, wrong shape
    (fb / "no-id").mkdir()
    (fb / "no-id" / "job.json").write_text(json.dumps({"status": "done", "created": 1.0}), encoding="utf-8")
    found = Storage(dl, fb).read_saved()
    assert sorted(j["id"] for _, j in found) == ["a", "b"]


def test_read_saved_with_missing_roots_returns_empty(tmp_path):
    assert Storage(tmp_path / "x", tmp_path / "y").read_saved() == []


def test_save_then_read_round_trip(tmp_path):
    st = Storage(tmp_path, tmp_path / "fallback")
    d = tmp_path / "rt"
    d.mkdir()
    st.save_job(
        {"id": "rt", "dir": str(d), "status": "done", "created": 1.0, "title": "Лекция: 1/2 «кавычки»", "files": []}
    )
    ((folder, job),) = [x for x in st.read_saved() if x[1]["id"] == "rt"]
    assert folder == d
    assert job["title"] == "Лекция: 1/2 «кавычки»"


def test_list_files_skips_temp_parts_json_and_subfolders_and_sorts(tmp_path):
    st = Storage(tmp_path, tmp_path / "fb")
    d = tmp_path / "job"
    (d / "sub").mkdir(parents=True)
    names = [
        "Видео 1 [ab].mp4",
        "b.mkv",
        "a b (1).m4a",
        "clip.MP4.part",
        "x.ytdl",
        "job.json",
        "tmp.TMP",
        "z.part-Frag3",
        "sub_file.webm",
    ]
    for n in names:
        (d / n).write_bytes(b"12")
    files = st.list_files(d)
    got = [f["name"] for f in files]
    assert got == sorted(got)
    assert "Видео 1 [ab].mp4" in got and "a b (1).m4a" in got
    assert "clip.MP4.part" not in got and "x.ytdl" not in got and "job.json" not in got
    assert "tmp.TMP" not in got  # suffix compare is case-insensitive
    assert "sub" not in got
    assert all(f["size"] == 2 for f in files)
    assert {".part", ".ytdl", ".json", ".temp", ".tmp"} == SKIP_EXT


def test_list_files_of_missing_folder_is_empty(tmp_path):
    assert Storage(tmp_path, tmp_path).list_files(tmp_path / "nope") == []


def test_file_entry_returns_none_for_missing_and_folder(tmp_path):
    st = Storage(tmp_path, tmp_path)
    assert st.file_entry(tmp_path / "missing.mp4") is None
    assert st.file_entry(tmp_path) is None  # a folder is not a file
    f = tmp_path / "ok ✨.mp4"
    f.write_bytes(b"abc")
    assert st.file_entry(f) == {"name": "ok ✨.mp4", "size": 3}


def test_remove_dir_is_silent_for_missing_folder_and_removes_tree(tmp_path):
    st = Storage(tmp_path, tmp_path)
    st.remove_dir(tmp_path / "missing")  # no exception
    d = tmp_path / "tree"
    (d / "inner").mkdir(parents=True)
    (d / "inner" / "f.mp4").write_bytes(b"x")
    st.remove_dir(d)
    assert not d.exists()
