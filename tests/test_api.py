"""HTTP transport (api.py) through the in-process ASGI client; services are real, adapters are fakes.

No HTTP server, no httpx: tests/asgi_client.py drives the FastAPI app directly.
"""

import json
import shutil
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from asgi_client import request

from api import create_app
from download.presets import QUALITY
from errors import ServiceError, Unavailable
from jobs.service import JobService
from jobs.storage import Storage
from jobs.store import JobStore
from transcribe.service import TranscribeService
from update.service import UpdateService


@pytest.fixture
def app_env(tmp_path):
    store = JobStore()
    storage = Storage(tmp_path / "storage", tmp_path / "fallback")
    submitted = []
    jobs = JobService(store, storage, submitted.append, keep_days=7, qualities=QUALITY)
    transcribe = TranscribeService(jobs, store, storage, None, "")  # Whisper disabled
    pip = SimpleNamespace(result=(True, "Successfully installed yt-dlp"), calls=0, restarts=0)

    def fake_pip():
        pip.calls += 1
        return pip.result

    def fake_restart(on_failure):
        pip.restarts += 1

    updater = UpdateService(jobs, fake_pip, fake_restart)
    app = create_app(
        jobs,
        transcribe,
        updater,
        page=lambda: "<html>page</html>",
        health=lambda: {"ok": True, "active": jobs.active_count()},
    )
    return SimpleNamespace(app=app, store=store, storage=storage, jobs=jobs, submitted=submitted, pip=pip, tmp=tmp_path)


_seq = iter(range(10_000))


def make_job(env, status="done", files=("video.mp4",), **extra):
    jid = f"api-{next(_seq)}"
    d = env.storage.create_job_dir(jid)
    entries = []
    for name in files:
        (d / name).write_bytes(f"<{name}>".encode())
        entries.append({"name": name, "size": len(f"<{name}>".encode())})
    job = {
        "id": jid,
        "dir": str(d),
        "url": "https://example.com/v",
        "quality": "compat",
        "status": status,
        "phase": "Готово",
        "percent": 100,
        "title": "t",
        "files": entries,
        "created": time.time(),
    }
    job.update(extra)
    env.store.add(job)
    return job


# ---- page and health
def test_get_root_returns_html_page(app_env):
    r = request(app_env.app, "GET", "/")
    assert r.status == 200
    assert r.headers["content-type"].startswith("text/html")
    assert r.text == "<html>page</html>"


def test_get_health_returns_service_dict(app_env):
    r = request(app_env.app, "GET", "/health")
    assert r.status == 200 and r.json() == {"ok": True, "active": 0}


# ---- create / list
def test_post_job_returns_public_job_and_submits(app_env):
    r = request(app_env.app, "POST", "/api/jobs", json={"url": "https://example.com/v", "quality": "mp3"})
    assert r.status == 200
    body = r.json()
    assert body["status"] == "queued" and body["quality"] == "mp3"
    assert not any(k.startswith("_") for k in body)
    assert len(app_env.submitted) == 1


def test_post_job_quality_defaults_to_compat(app_env):
    r = request(app_env.app, "POST", "/api/jobs", json={"url": "https://example.com/v"})
    assert r.json()["quality"] == "compat"


def test_post_job_invalid_link_is_400_with_detail(app_env):
    r = request(app_env.app, "POST", "/api/jobs", json={"url": "ftp://x"})
    assert r.status == 400
    assert r.json() == {"detail": "Нужна ссылка, начинающаяся с http:// или https://"}
    assert app_env.submitted == []


@pytest.mark.parametrize(
    "payload", [{}, {"quality": "compat"}, {"url": None}, {"url": "https://x", "quality": None}, {"url": 123}]
)
def test_post_job_schema_violations_are_422(app_env, payload):
    r = request(app_env.app, "POST", "/api/jobs", json=payload)
    assert r.status == 422
    assert app_env.submitted == []


def test_get_jobs_lists_newest_first_without_internal_keys(app_env):
    old = make_job(app_env, created=1000.0, _cancel=True)
    new = make_job(app_env, created=2000.0)
    r = request(app_env.app, "GET", "/api/jobs")
    ids = [j["id"] for j in r.json()]
    assert ids.index(new["id"]) < ids.index(old["id"])
    assert all(not any(k.startswith("_") for k in j) for j in r.json())


# ---- files
def test_download_file_returns_bytes_with_filename_header(app_env):
    job = make_job(app_env, files=("Лекция 1 [ab].mp4",))
    r = request(app_env.app, "GET", f"/api/jobs/{job['id']}/file/0")
    assert r.status == 200
    assert r.headers["content-type"] == "application/octet-stream"
    assert r.body == "<Лекция 1 [ab].mp4>".encode()
    assert quote("Лекция 1 [ab].mp4") in r.headers["content-disposition"]


@pytest.mark.parametrize(
    "index, status, body",
    [
        ("abc", 422, None),  # not an integer: rejected by the route
        ("-1", 404, None),  # negative: never matches the route
        ("9", 404, {"detail": "Файл не найден"}),  # out of range: service NotFound
    ],
)
def test_bad_file_index_is_rejected(app_env, index, status, body):
    job = make_job(app_env)
    r = request(app_env.app, "GET", f"/api/jobs/{job['id']}/file/{index}")
    assert r.status == status
    if body is not None:
        assert r.json() == body


def test_file_unknown_job_and_percent_encoded_junk_id_are_404(app_env):
    assert request(app_env.app, "GET", "/api/jobs/nope/file/0").json() == {"detail": "Задача не найдена"}
    # Percent-decoded to "../etc": a slash can never match a path segment, and no folder is touched.
    assert request(app_env.app, "GET", "/api/jobs/..%2Fetc/file/0").status == 404
    assert request(app_env.app, "GET", "/api/jobs/%D0%B2%D0%B8%D0%B4/file/0").status == 404


def test_file_offline_folder_is_503_with_message(app_env):
    job = make_job(app_env)
    shutil.rmtree(job["dir"])
    r = request(app_env.app, "GET", f"/api/jobs/{job['id']}/file/0")
    assert r.status == 503
    assert r.json()["detail"].startswith("Папка недоступна (диск отключён?): ")


# ---- transcription routes (feature disabled)
def test_transcribe_when_disabled_is_400(app_env):
    job = make_job(app_env)
    r = request(app_env.app, "POST", f"/api/jobs/{job['id']}/transcribe")
    assert r.status == 400 and r.json()["detail"] == "Распознавание выключено (WHISPER_URL пуст)"


def test_transcript_route_serves_text_with_charset(app_env):
    job = make_job(app_env, tr={"status": "done", "files": [{"name": "Конспект.txt", "size": 3}]})
    (Path(job["dir"]) / "Конспект.txt").write_bytes("да".encode())
    r = request(app_env.app, "GET", f"/api/jobs/{job['id']}/tr/0")
    assert r.status == 200
    assert r.headers["content-type"] == "text/plain; charset=utf-8"
    assert r.body.decode("utf-8") == "да"


# ---- delete
def test_delete_queued_job_reports_cancelled(app_env):
    job = make_job(app_env, status="queued", files=())
    r = request(app_env.app, "DELETE", f"/api/jobs/{job['id']}")
    assert r.status == 200 and r.json() == {"ok": True, "cancelled": True}


def test_delete_finished_job_then_again_is_404(app_env):
    job = make_job(app_env)
    assert request(app_env.app, "DELETE", f"/api/jobs/{job['id']}").json() == {"ok": True}
    r = request(app_env.app, "DELETE", f"/api/jobs/{job['id']}")
    assert r.status == 404 and r.json() == {"detail": "Задача не найдена"}


# ---- update
def test_update_success_returns_output_and_schedules_restart(app_env):
    r = request(app_env.app, "POST", "/api/update")
    assert r.status == 200
    assert r.json() == {"ok": True, "output": "Successfully installed yt-dlp", "restarting": True}
    assert app_env.pip.restarts == 1


# ---- error handler
@pytest.mark.parametrize("exc, status", [(Unavailable("Папка недоступна"), 503), (ServiceError("boom"), 500)])
def test_service_error_handler_maps_status_and_message(app_env, exc, status):
    handler = app_env.app.exception_handlers[ServiceError]
    resp = handler(None, exc)
    assert resp.status_code == status
    assert json.loads(resp.body.decode("utf-8")) == {"detail": exc.message}
