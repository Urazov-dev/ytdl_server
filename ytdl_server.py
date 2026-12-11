"""
ytdl-server: local web UI for downloading videos from YouTube, X (Twitter)
and other sites supported by yt-dlp. Open http://<PC-IP>:9100/ , paste a link, pick quality,
download the file. Settings: ytdl.env next to this file (KEY=VALUE), environment variables win.

Layer: entry point. Exports: main(), build_app(), setup_logging(). Loops and port wait: runtime/.
main() reads settings, sets up logging, updates yt-dlp with pip (UPDATE_ON_START=1), then
build_app() wires store, storage, services and adapters into the FastAPI app; main() restores
saved jobs, starts the cleanup and transcription loops and runs uvicorn.
Easy to break: modules that import yt_dlp are imported inside build_app(), after the pip update,
so the fresh version is loaded; ytdl_service.ps1 starts and stops this file by its name.
"""

import logging
import shutil
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from logging.handlers import RotatingFileHandler
from pathlib import Path

from config import Settings, load_settings
from runtime.periodic import start_periodic
from runtime.port_wait import wait_port_free

SCRIPT = Path(__file__).resolve()
BASE_DIR = SCRIPT.parent
log = logging.getLogger("ytdl")


def setup_logging(log_file: str) -> None:
    log.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    for h in (
        logging.StreamHandler(sys.stdout),
        RotatingFileHandler(log_file, maxBytes=5_000_000, backupCount=3, encoding="utf-8"),
    ):
        h.setFormatter(fmt)
        log.addHandler(h)


def build_app(settings: Settings, script: Path = SCRIPT):
    """Wire every part together. Returns (app, jobs, transcribe)."""
    from api import create_app
    from download.presets import QUALITY
    from download.service import run_job
    from download.ytdlp_adapter import YtdlpDownloader, ytdlp_version
    from health import health_report
    from jobs.service import JobService
    from jobs.storage import Storage
    from jobs.store import JobStore
    from transcribe.service import TranscribeService
    from transcribe.whisper_client import WhisperClient
    from update.pip_adapter import pip_update_ytdlp
    from update.restart import restart_process
    from update.service import UpdateService
    from web.page import render_page

    store = JobStore()
    storage = Storage(settings.download_dir, settings.fallback_dir)
    downloader = YtdlpDownloader(settings.max_items, settings.deno_path, settings.ffmpeg_path, settings.cookies_file)
    executor = ThreadPoolExecutor(max_workers=settings.max_parallel)
    jobs = JobService(
        store,
        storage,
        lambda job: executor.submit(run_job, job, store, storage, downloader),
        settings.keep_days,
        qualities=QUALITY,
    )
    client = WhisperClient(settings.whisper_url, settings.whisper_api_key) if settings.whisper_url else None
    transcribe = TranscribeService(jobs, store, storage, client, settings.whisper_formats)
    updater = UpdateService(
        jobs,
        pip_update_ytdlp,
        lambda: threading.Thread(target=restart_process, args=(script, script.parent), daemon=True).start(),
    )
    version = ytdlp_version()
    app = create_app(
        jobs,
        transcribe,
        updater,
        page=lambda: render_page(QUALITY, version, transcribe.enabled),
        health=lambda: health_report(settings, storage, jobs, version),
    )
    return app, jobs, transcribe


def main() -> None:
    settings = load_settings(BASE_DIR)
    setup_logging(settings.log_file)
    if settings.update_on_start:  # before yt_dlp is imported, so the fresh version is loaded
        from update.pip_adapter import pip_update_ytdlp
        from update.service import update_on_start

        update_on_start(pip_update_ytdlp)

    import uvicorn

    from download.ytdlp_adapter import ytdlp_version

    app, jobs, transcribe = build_app(settings)
    jobs.restore_saved()
    start_periodic(jobs.cleanup_expired, 3600)
    start_periodic(transcribe.poll_once, 3, first_delay=3)
    wait_port_free(settings.host, settings.port)
    log.info(
        "ytdl-server on http://%s:%s  yt-dlp %s  deno=%s  ffmpeg=%s  storage=%s",
        settings.host,
        settings.port,
        ytdlp_version(),
        settings.deno_path or shutil.which("deno"),
        settings.ffmpeg_path or shutil.which("ffmpeg"),
        jobs.storage.current_dir(),
    )
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="warning")


if __name__ == "__main__":
    main()
