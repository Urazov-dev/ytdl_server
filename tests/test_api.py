"""HTTP transport (api.py) through the in-process ASGI client; services are real, adapters are fakes.

No HTTP server, no httpx: tests/asgi_client.py drives the FastAPI app directly.
"""
import json
import shutil
import time
from download.presets import QUALITY
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import pytest

from api import create_app
from asgi_client import request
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

    def fake_restart():
        pip.restarts += 1

    updater = UpdateService(jobs, fake_pip, fake_restart)
    app = create_app(jobs, transcribe, updater,
                     page=lambda: "<html>page</html>",
                     health=lambda: {"ok": True, "active": jobs.active_count()})
    return SimpleNamespace(app=app, store=store, storage=storage, jobs=jobs, submitted=submitted, pip=pip,
                           tmp=tmp_path)


_seq = iter(range(10_000))


def make_job(env, status="done", files=("video.mp4",), **extra):
    jid = f"api-{next(_seq)}"
    d = env.storage.create_job_dir(jid)
    entries = []
    for name in files:
        (d / name).write_bytes(f"<{name}>".encode("utf-8"))
        entries.append({"name": name, "size": len(f"<{name}>".encode("utf-8"))})
    job = {"id": jid, "dir": str(d), "url": "https://example.com/v", "quality": "compat", "status": status,
           "phase": "Готово", "percent": 100, "title": "t", "files": entries, "created": time.time()}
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


def test_query_string_does_not_change_routing(app_env):
    assert request(app_env.app, "GET", "/health?x=1&y=%D0%96").status == 200
    assert request(app_env.app, "GET", "/api/jobs?url=https%3A%2F%2Fe.x%2Fv").status == 200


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


def test_post_job_unknown_quality_is_400(app_env):
    r = request(app_env.app, "POST", "/api/jobs", json={"url": "https://x.y", "quality": "8k"})
    assert r.status == 400 and r.json()["detail"] == "Неизвестное качество: 8k"


@pytest.mark.parametrize("payload", [{}, {"quality": "compat"}, {"url": None}, {"url": "https://x", "quality": None},
                                     {"url": 123}])
def test_post_job_schema_violations_are_422(app_env, payload):
    r = request(app_env.app, "POST", "/api/jobs", json=payload)
    assert r.status == 422
    assert app_env.submitted == []


def test_post_job_malformed_json_is_422(app_env):
    r = request(app_env.app, "POST", "/api/jobs", content=b"{not json",
                headers={"content-type": "application/json"})
    assert r.status == 422


def test_post_job_with_cyrillic_and_emoji_url_round_trips_unicode(app_env):
    url = "https://example.com/видео?q=✨&t=1"
    r = request(app_env.app, "POST", "/api/jobs", json={"url": url})
    assert r.status == 200 and r.json()["url"] == url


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
    assert r.body == "<Лекция 1 [ab].mp4>".encode("utf-8")
    assert quote("Лекция 1 [ab].mp4") in r.headers["content-disposition"]


def test_file_index_not_an_integer_is_422(app_env):
    job = make_job(app_env)
    assert request(app_env.app, "GET", f"/api/jobs/{job['id']}/file/abc").status == 422


def test_file_negative_index_does_not_match_route_so_404(app_env):
    job = make_job(app_env)
    assert request(app_env.app, "GET", f"/api/jobs/{job['id']}/file/-1").status == 404


def test_file_index_out_of_range_is_404_with_detail(app_env):
    job = make_job(app_env)
    r = request(app_env.app, "GET", f"/api/jobs/{job['id']}/file/9")
    assert r.status == 404 and r.json() == {"detail": "Файл не найден"}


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


def test_file_deleted_on_disk_is_404_file_deleted(app_env):
    job = make_job(app_env)
    (Path(job["dir"]) / "video.mp4").unlink()
    r = request(app_env.app, "GET", f"/api/jobs/{job['id']}/file/0")
    assert r.status == 404 and r.json() == {"detail": "Файл удалён"}


def test_file_route_on_queued_job_without_files_is_404(app_env):
    job = make_job(app_env, status="queued", files=())
    assert request(app_env.app, "GET", f"/api/jobs/{job['id']}/file/0").status == 404


# ---- transcription routes (feature disabled)
def test_transcribe_when_disabled_is_400(app_env):
    job = make_job(app_env)
    r = request(app_env.app, "POST", f"/api/jobs/{job['id']}/transcribe")
    assert r.status == 400 and r.json()["detail"] == "Распознавание выключено (WHISPER_URL пуст)"


def test_transcript_route_without_transcripts_is_404(app_env):
    job = make_job(app_env)
    r = request(app_env.app, "GET", f"/api/jobs/{job['id']}/tr/0")
    assert r.status == 404 and r.json() == {"detail": "Файл не найден"}


def test_transcript_route_serves_text_with_charset(app_env):
    job = make_job(app_env, tr={"status": "done", "files": [{"name": "Конспект.txt", "size": 3}]})
    (Path(job["dir"]) / "Конспект.txt").write_bytes("да".encode("utf-8"))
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
def test_update_while_download_running_is_409(app_env):
    make_job(app_env, status="running", files=())
    r = request(app_env.app, "POST", "/api/update")
    assert r.status == 409
    assert app_env.pip.calls == 0 and app_env.pip.restarts == 0


def test_update_success_returns_output_and_schedules_restart(app_env):
    r = request(app_env.app, "POST", "/api/update")
    assert r.status == 200
    assert r.json() == {"ok": True, "output": "Successfully installed yt-dlp", "restarting": True}
    assert app_env.pip.restarts == 1


def test_update_pip_failure_is_500_and_no_restart(app_env):
    app_env.pip.result = (False, "ERROR: network")
    r = request(app_env.app, "POST", "/api/update")
    assert r.status == 500
    assert r.json()["detail"] == "Обновление не удалось: ERROR: network"
    assert app_env.pip.restarts == 0


# ---- error handler
def test_service_error_handler_maps_status_and_message(app_env):
    handler = app_env.app.exception_handlers[ServiceError]
    resp = handler(None, Unavailable("Папка недоступна"))
    assert resp.status_code == 503
    assert json.loads(resp.body.decode("utf-8")) == {"detail": "Папка недоступна"}


def test_base_service_error_defaults_to_500(app_env):
    handler = app_env.app.exception_handlers[ServiceError]
    assert handler(None, ServiceError("boom")).status_code == 500


def test_unmapped_route_is_404_without_detail_body_shape_change(app_env):
    assert request(app_env.app, "GET", "/no/such/route").status == 404


def test_trailing_slash_on_collection_redirects_to_canonical_path(app_env):
    r = request(app_env.app, "GET", "/api/jobs/")
    assert r.status == 307
    assert r.headers["location"].endswith("/api/jobs")
