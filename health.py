"""GET /health report: versions, tool paths, cookies, storage folders, Whisper URL, active jobs.

Layer: service. Exports: health_report().
health_report(settings, storage, jobs, ytdlp_version, which=shutil.which, is_file=os.path.isfile)
looks tools up through the injected which / is_file, so tests pass fakes.
Easy to break: ytdl_service.ps1 status and README read these keys (storage_now, download_dir,
fallback_dir); keep them stable.
"""

import os
import shutil


def health_report(settings, storage, jobs, ytdlp_version: str, which=shutil.which, is_file=os.path.isfile) -> dict:
    cookies = settings.cookies_file
    return {
        "ok": True,
        "yt_dlp": ytdlp_version,
        "deno": settings.deno_path or which("deno"),
        "ffmpeg": settings.ffmpeg_path or which("ffmpeg"),
        "cookies": bool(cookies and is_file(cookies)),
        "download_dir": str(settings.download_dir),
        "fallback_dir": str(settings.fallback_dir),
        "storage_now": str(storage.current_dir()),
        "whisper_url": settings.whisper_url or None,
        "active": jobs.active_count(),
    }
