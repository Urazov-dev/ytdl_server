"""The /health report (health.py) with fake tool lookups and temp folders."""

from types import SimpleNamespace

import pytest

from config import load_settings
from download.presets import QUALITY
from health import health_report
from jobs.service import JobService
from jobs.storage import Storage
from jobs.store import JobStore


@pytest.fixture
def parts(tmp_path):
    settings = load_settings(
        tmp_path,
        {
            "YTDL_ENV_FILE": str(tmp_path / "none.env"),
            "DOWNLOAD_DIR": str(tmp_path / "storage"),
            "FALLBACK_DIR": str(tmp_path / "fallback"),
        },
    )
    store = JobStore()
    storage = Storage(settings.download_dir, settings.fallback_dir)
    jobs = JobService(store, storage, lambda job: None, keep_days=7, qualities=QUALITY)
    return SimpleNamespace(settings=settings, storage=storage, jobs=jobs, store=store, tmp=tmp_path)


def test_health_uses_settings_paths_and_fake_tool_lookup(parts):
    report = health_report(
        parts.settings,
        parts.storage,
        parts.jobs,
        "2026.1.1",
        which=lambda name: f"/usr/bin/{name}",
        is_file=lambda p: False,
    )
    assert report["ok"] is True and report["yt_dlp"] == "2026.1.1"
    assert report["deno"] == "/usr/bin/deno" and report["ffmpeg"] == "/usr/bin/ffmpeg"
    assert report["cookies"] is False
    assert report["download_dir"] == str(parts.settings.download_dir)
    assert report["fallback_dir"] == str(parts.settings.fallback_dir)
    assert report["whisper_url"] == "http://127.0.0.1:9000"
    assert report["active"] == 0


def test_health_prefers_configured_tool_paths_over_lookup(parts):
    settings = load_settings(
        parts.tmp,
        {
            "YTDL_ENV_FILE": str(parts.tmp / "n.env"),
            "DENO_PATH": r"C:\tools\deno.exe",
            "FFMPEG_PATH": r"D:\ff mpeg\ff.exe",
        },
    )
    report = health_report(
        settings,
        parts.storage,
        parts.jobs,
        "v",
        which=lambda name: pytest.fail("lookup must not run"),
        is_file=lambda p: False,
    )
    assert report["deno"] == r"C:\tools\deno.exe" and report["ffmpeg"] == r"D:\ff mpeg\ff.exe"


def test_health_reports_missing_tools_as_none(parts):
    report = health_report(
        parts.settings, parts.storage, parts.jobs, "v", which=lambda name: None, is_file=lambda p: False
    )
    assert report["deno"] is None and report["ffmpeg"] is None


def test_health_cookies_true_only_when_file_exists(parts):
    cookies = parts.settings.cookies_file
    assert (
        health_report(
            parts.settings, parts.storage, parts.jobs, "v", which=lambda n: None, is_file=lambda p: p == cookies
        )["cookies"]
        is True
    )
    assert (
        health_report(parts.settings, parts.storage, parts.jobs, "v", which=lambda n: None, is_file=lambda p: False)[
            "cookies"
        ]
        is False
    )


def test_health_whisper_url_none_when_disabled_and_counts_active(parts):
    settings = load_settings(parts.tmp, {"YTDL_ENV_FILE": str(parts.tmp / "n.env"), "WHISPER_URL": ""})
    parts.store.add({"id": "a", "status": "running", "created": 1.0})
    parts.store.add({"id": "b", "status": "queued", "created": 2.0})
    parts.store.add({"id": "c", "status": "done", "created": 3.0})
    report = health_report(settings, parts.storage, parts.jobs, "v", which=lambda n: None, is_file=lambda p: False)
    assert report["whisper_url"] is None
    assert report["active"] == 2


def test_health_storage_now_is_current_root_and_creates_it(parts):
    report = health_report(
        parts.settings, parts.storage, parts.jobs, "v", which=lambda n: None, is_file=lambda p: False
    )
    assert report["storage_now"] == str(parts.tmp / "storage")
    assert (parts.tmp / "storage").is_dir()
