"""yt-dlp as a library: build options, fetch info, download, report progress through callbacks.

Layer: adapter (yt-dlp). Exports: YtdlpDownloader, ytdlp_version() (Cancelled comes from download/cancelled.py).
YtdlpDownloader(max_items, deno_path, ffmpeg_path, cookies_file).download(url, out_dir, quality, events)
calls events.on_info(info) before downloading, events.on_progress(d) / on_postprocess(d) from
yt-dlp hooks, events.on_ffmpeg() / on_warning(msg) / on_error(msg) from its logger, and raises
Cancelled from a hook as soon as events.should_cancel() is true.
Easy to break: yt_dlp is imported here, so the entry point must run the pip update before importing
this module; "noplaylist" keeps watch?v=..&list=.. to one video.
"""

import json
from pathlib import Path

import yt_dlp

from download.cancelled import Cancelled  # re-exported for callers of the adapter
from download.presets import DEFAULT_QUALITY, QUALITY


def ytdlp_version() -> str:
    return yt_dlp.version.__version__


class _Logger:
    def __init__(self, events):
        self.events = events

    def debug(self, msg):
        if msg.startswith("[debug]"):
            return
        if "[Merger]" in msg or "[ExtractAudio]" in msg or "[VideoConvertor]" in msg:
            self.events.on_ffmpeg()

    def info(self, msg):
        pass

    def warning(self, msg):
        self.events.on_warning(msg)

    def error(self, msg):
        self.events.on_error(msg)


class YtdlpDownloader:
    def __init__(self, max_items: int, deno_path: str = "", ffmpeg_path: str = "", cookies_file: str = ""):
        self.max_items = max_items
        self.deno_path = deno_path
        self.ffmpeg_path = ffmpeg_path
        self.cookies_file = cookies_file

    def build_opts(self, out_dir: Path, quality: str, events) -> dict:
        q = QUALITY.get(quality, QUALITY[DEFAULT_QUALITY])

        def progress(d):
            if events.should_cancel():
                raise Cancelled()
            events.on_progress(d)

        def postprocess(d):
            if events.should_cancel():
                raise Cancelled()
            events.on_postprocess(d)

        opts = {
            "outtmpl": str(Path(out_dir) / "%(title).120B [%(id)s].%(ext)s"),
            "windowsfilenames": True,
            "noplaylist": True,  # youtube watch?v=..&list=.. -> only the video
            "playlistend": self.max_items,  # multi-video tweets / explicit playlists
            "progress_hooks": [progress],
            "postprocessor_hooks": [postprocess],
            "logger": _Logger(events),
            "noprogress": True,
            "retries": 5,
            "fragment_retries": 5,
            "concurrent_fragment_downloads": 4,
            "overwrites": True,
        }
        opts.update(json.loads(json.dumps(q["opts"])))  # deep copy
        if self.deno_path:
            opts["js_runtimes"] = {"deno": {"path": self.deno_path}}
        if self.ffmpeg_path:
            opts["ffmpeg_location"] = self.ffmpeg_path
        if self.cookies_file and Path(self.cookies_file).is_file():
            opts["cookiefile"] = self.cookies_file
        return opts

    def download(self, url: str, out_dir: Path, quality: str, events) -> None:
        with yt_dlp.YoutubeDL(self.build_opts(out_dir, quality, events)) as ydl:
            info = ydl.extract_info(url, download=False)
            if info is None:
                raise RuntimeError("Не удалось получить информацию о видео")
            events.on_info(info)
            ydl.process_ie_result(info, download=True)
