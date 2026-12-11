"""Wiring (ytdl_server.build_app) with temp settings: no thread, subprocess or network side effects at build time."""

import logging
import subprocess
import threading
from pathlib import Path

import pytest
from asgi_client import request

from config import load_settings


def _settings(tmp_path, **env):
    base = {
        "YTDL_ENV_FILE": str(tmp_path / "none.env"),
        "DOWNLOAD_DIR": str(tmp_path / "storage"),
        "FALLBACK_DIR": str(tmp_path / "fallback"),
        "WHISPER_URL": "",
    }
    base.update(env)
    return load_settings(tmp_path, base)


@pytest.fixture
def no_process_calls(monkeypatch):
    """Building the app must not start pip, a server copy or any subprocess."""

    def boom(*a, **k):
        raise AssertionError("subprocess must not run while building the app")

    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)


def test_importing_entry_point_has_no_side_effects():
    import ytdl_server

    assert callable(ytdl_server.build_app) and callable(ytdl_server.main)
    assert logging.getLogger("ytdl").handlers == []  # logging is set up only by main()


def test_build_app_returns_app_and_services_with_whisper_off(tmp_path, no_process_calls):
    import ytdl_server

    before = threading.active_count()
    app, jobs, transcribe = ytdl_server.build_app(_settings(tmp_path))
    assert transcribe.enabled is False
    assert jobs.storage.download_dir == tmp_path / "storage"
    assert jobs.storage.fallback_dir == tmp_path / "fallback"
    assert threading.active_count() == before  # no worker or loop thread started yet
    paths = {getattr(r, "path", None) for r in app.routes}
    assert {
        "/",
        "/api/jobs",
        "/api/jobs/{jid}/file/{n}",
        "/api/jobs/{jid}/transcribe",
        "/api/jobs/{jid}/tr/{n}",
        "/api/update",
        "/health",
    } <= paths


def test_build_app_enables_whisper_only_when_url_set(tmp_path, no_process_calls):
    import ytdl_server

    _, _, transcribe = ytdl_server.build_app(_settings(tmp_path, WHISPER_URL="http://127.0.0.1:1/"))
    assert transcribe.enabled is True
    assert transcribe.client.url == "http://127.0.0.1:1"  # trailing slash removed by config


def test_page_route_renders_quality_options_and_whisper_flag(tmp_path, no_process_calls):
    import ytdl_server

    app, _, _ = ytdl_server.build_app(_settings(tmp_path))
    r = request(app, "GET", "/")
    assert r.status == 200
    assert '<option value="compat">' in r.text and '<option value="m4a">' in r.text
    assert "{{" not in r.text


def test_health_route_reports_configured_folders(tmp_path, no_process_calls):
    import ytdl_server

    app, _, _ = ytdl_server.build_app(_settings(tmp_path))
    body = request(app, "GET", "/health").json()
    assert body["download_dir"] == str(tmp_path / "storage")
    assert body["fallback_dir"] == str(tmp_path / "fallback")
    assert body["whisper_url"] is None and body["active"] == 0
    assert Path(body["storage_now"]).is_dir()


def test_saved_jobs_are_visible_through_the_wired_app_after_restore(tmp_path, no_process_calls):
    import json

    import ytdl_server

    settings = _settings(tmp_path)
    d = tmp_path / "fallback" / "old-job"
    d.mkdir(parents=True)
    (d / "job.json").write_text(
        json.dumps({"id": "old-job", "status": "running", "files": [], "created": 1.0, "url": "https://e.x/v"}),
        encoding="utf-8",
    )
    app, jobs, _ = ytdl_server.build_app(settings)
    jobs.restore_saved()  # what main() does after build_app()
    listed = request(app, "GET", "/api/jobs").json()
    assert [j["id"] for j in listed] == ["old-job"]
    assert listed[0]["status"] == "error"
    assert listed[0]["error"] == "Сервер был перезапущен во время скачивания"


def test_build_app_with_unicode_storage_path(tmp_path, no_process_calls, monkeypatch):
    import download.service
    import ytdl_server

    # The pool would run the real yt-dlp worker against the network; replace the worker with a no-op.
    monkeypatch.setattr(download.service, "run_job", lambda *a, **k: None)
    root = tmp_path / "Хранилище ytdl"
    app, _, _ = ytdl_server.build_app(_settings(tmp_path, DOWNLOAD_DIR=str(root)))
    r = request(app, "POST", "/api/jobs", json={"url": "https://example.com/v", "quality": "compat"})
    assert r.status == 200
    job_id = r.json()["id"]
    assert (root / job_id).is_dir()
