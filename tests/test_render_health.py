"""Page rendering (web/page.py) and the /health report (health.py) with fake tool lookups."""
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from config import load_settings
from download.presets import QUALITY
from health import health_report
from jobs.service import JobService
from jobs.storage import Storage
from jobs.store import JobStore
from web.page import render_page


# ---- render_page
def test_render_fills_every_placeholder():
    html = render_page(QUALITY, "2026.1.1", True)
    # CSS legitimately contains "}}", so check the three real placeholder tokens only.
    for token in ("{{OPTIONS}}", "{{VERSION}}", "{{WHISPER}}"):
        assert token not in html
    assert "2026.1.1" in html


def test_render_lists_every_quality_as_option_in_order():
    html = render_page(QUALITY, "v", False)
    values = re.findall(r'<option value="([^"]+)">', html)
    assert values == list(QUALITY.keys())
    assert QUALITY["mp3"]["label"] in html


def test_render_whisper_flag_is_js_boolean_literal():
    on = render_page(QUALITY, "v", True)
    off = render_page(QUALITY, "v", False)
    assert "true" in on and "{{WHISPER}}" not in on
    assert off != on


def test_render_is_repeatable_and_does_not_change_the_quality_table():
    before = repr(QUALITY)
    a = render_page(QUALITY, "v", False)
    b = render_page(QUALITY, "v", False)
    assert a == b
    assert repr(QUALITY) == before


def test_render_with_empty_quality_table_has_no_options():
    html = render_page({}, "v", False)
    assert "<option" not in html and "{{OPTIONS}}" not in html


def test_render_keeps_cyrillic_labels_as_utf8_text():
    html = render_page({"x": {"label": "Только звук MP3"}}, "v", False)
    assert "Только звук MP3" in html


def test_template_file_is_next_to_module():
    import web.page as page
    assert Path(page.__file__).with_name("page.html").is_file()


# ---- health_report
@pytest.fixture
def parts(tmp_path):
    settings = load_settings(tmp_path, {"YTDL_ENV_FILE": str(tmp_path / "none.env"),
                                        "DOWNLOAD_DIR": str(tmp_path / "storage"),
                                        "FALLBACK_DIR": str(tmp_path / "fallback")})
    store = JobStore()
    storage = Storage(settings.download_dir, settings.fallback_dir)
    jobs = JobService(store, storage, lambda job: None, keep_days=7, qualities=QUALITY)
    return SimpleNamespace(settings=settings, storage=storage, jobs=jobs, store=store, tmp=tmp_path)


def test_health_uses_settings_paths_and_fake_tool_lookup(parts):
    report = health_report(parts.settings, parts.storage, parts.jobs, "2026.1.1",
                           which=lambda name: f"/usr/bin/{name}", is_file=lambda p: False)
    assert report["ok"] is True and report["yt_dlp"] == "2026.1.1"
    assert report["deno"] == "/usr/bin/deno" and report["ffmpeg"] == "/usr/bin/ffmpeg"
    assert report["cookies"] is False
    assert report["download_dir"] == str(parts.settings.download_dir)
    assert report["fallback_dir"] == str(parts.settings.fallback_dir)
    assert report["whisper_url"] == "http://127.0.0.1:9000"
    assert report["active"] == 0


def test_health_prefers_configured_tool_paths_over_lookup(parts):
    settings = load_settings(parts.tmp, {"YTDL_ENV_FILE": str(parts.tmp / "n.env"),
                                         "DENO_PATH": r"C:\tools\deno.exe", "FFMPEG_PATH": r"D:\ff mpeg\ff.exe"})
    report = health_report(settings, parts.storage, parts.jobs, "v",
                           which=lambda name: pytest.fail("lookup must not run"), is_file=lambda p: False)
    assert report["deno"] == r"C:\tools\deno.exe" and report["ffmpeg"] == r"D:\ff mpeg\ff.exe"


def test_health_reports_missing_tools_as_none(parts):
    report = health_report(parts.settings, parts.storage, parts.jobs, "v",
                           which=lambda name: None, is_file=lambda p: False)
    assert report["deno"] is None and report["ffmpeg"] is None


def test_health_cookies_true_only_when_file_exists(parts):
    cookies = parts.settings.cookies_file
    assert health_report(parts.settings, parts.storage, parts.jobs, "v", which=lambda n: None,
                         is_file=lambda p: p == cookies)["cookies"] is True
    assert health_report(parts.settings, parts.storage, parts.jobs, "v", which=lambda n: None,
                         is_file=lambda p: False)["cookies"] is False


def test_health_whisper_url_none_when_disabled_and_counts_active(parts):
    settings = load_settings(parts.tmp, {"YTDL_ENV_FILE": str(parts.tmp / "n.env"), "WHISPER_URL": ""})
    parts.store.add({"id": "a", "status": "running", "created": 1.0})
    parts.store.add({"id": "b", "status": "queued", "created": 2.0})
    parts.store.add({"id": "c", "status": "done", "created": 3.0})
    report = health_report(settings, parts.storage, parts.jobs, "v", which=lambda n: None, is_file=lambda p: False)
    assert report["whisper_url"] is None
    assert report["active"] == 2


def test_health_storage_now_is_current_root_and_creates_it(parts):
    report = health_report(parts.settings, parts.storage, parts.jobs, "v", which=lambda n: None,
                           is_file=lambda p: False)
    assert report["storage_now"] == str(parts.tmp / "storage")
    assert (parts.tmp / "storage").is_dir()
