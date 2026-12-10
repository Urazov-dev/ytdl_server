"""yt-dlp adapter (download/ytdlp_adapter.py): options, hooks, cancel, logger routing. yt_dlp is faked."""
import pytest

import download.ytdlp_adapter as adapter
from download.presets import QUALITY
from download.ytdlp_adapter import Cancelled, YtdlpDownloader, ytdlp_version


class Events:
    def __init__(self, cancel=False):
        self.cancel = cancel
        self.log = []

    def should_cancel(self):
        return self.cancel

    def on_info(self, info):
        self.log.append(("info", info))

    def on_progress(self, d):
        self.log.append(("progress", d))

    def on_postprocess(self, d):
        self.log.append(("pp", d))

    def on_ffmpeg(self):
        self.log.append(("ffmpeg",))

    def on_warning(self, msg):
        self.log.append(("warning", msg))

    def on_error(self, msg):
        self.log.append(("error", msg))


def _dl(**kw):
    base = dict(max_items=3, deno_path="", ffmpeg_path="", cookies_file="")
    base.update(kw)
    return YtdlpDownloader(**base)


def test_build_opts_core_settings_and_template(tmp_path):
    out = tmp_path / "Видео папка"
    opts = _dl().build_opts(out, "compat", Events())
    assert opts["playlistend"] == 3
    assert opts["noplaylist"] is True
    assert opts["windowsfilenames"] is True
    assert opts["outtmpl"] == str(out / "%(title).120B [%(id)s].%(ext)s")
    assert opts["merge_output_format"] == "mp4"
    assert "js_runtimes" not in opts and "ffmpeg_location" not in opts and "cookiefile" not in opts


def test_unknown_quality_falls_back_to_default_preset(tmp_path):
    opts = _dl().build_opts(tmp_path, "9000p", Events())
    assert opts["merge_output_format"] == "mp4"
    assert opts["format_sort"] == QUALITY["compat"]["opts"]["format_sort"]


def test_build_opts_deep_copies_presets_so_quality_table_is_not_mutated(tmp_path):
    before = repr(QUALITY["mp3"]["opts"])
    opts = _dl().build_opts(tmp_path, "mp3", Events())
    opts["postprocessors"].append({"key": "Injected"})
    opts["format"] = "changed"
    assert repr(QUALITY["mp3"]["opts"]) == before


def test_deno_and_ffmpeg_paths_are_passed_when_set(tmp_path):
    opts = _dl(deno_path=r"C:\Program Files\deno\deno.exe", ffmpeg_path=r"D:\ff mpeg\bin").build_opts(
        tmp_path, "compat", Events())
    assert opts["js_runtimes"] == {"deno": {"path": r"C:\Program Files\deno\deno.exe"}}
    assert opts["ffmpeg_location"] == r"D:\ff mpeg\bin"


def test_cookies_only_when_file_exists(tmp_path):
    missing = _dl(cookies_file=str(tmp_path / "cookies.txt")).build_opts(tmp_path, "compat", Events())
    assert "cookiefile" not in missing
    real = tmp_path / "cookies.txt"
    real.write_text("# Netscape", encoding="utf-8")
    present = _dl(cookies_file=str(real)).build_opts(tmp_path, "compat", Events())
    assert present["cookiefile"] == str(real)


def test_progress_hook_forwards_when_not_cancelled(tmp_path):
    ev = Events()
    opts = _dl().build_opts(tmp_path, "compat", ev)
    opts["progress_hooks"][0]({"status": "downloading"})
    assert ev.log == [("progress", {"status": "downloading"})]


def test_progress_hook_raises_cancelled_when_flag_set(tmp_path):
    ev = Events(cancel=True)
    opts = _dl().build_opts(tmp_path, "compat", ev)
    with pytest.raises(Cancelled):
        opts["progress_hooks"][0]({"status": "downloading"})
    assert ev.log == []  # nothing is reported after cancel


def test_postprocess_hook_raises_cancelled_when_flag_set(tmp_path):
    ev = Events(cancel=True)
    opts = _dl().build_opts(tmp_path, "mp3", ev)
    with pytest.raises(Cancelled):
        opts["postprocessor_hooks"][0]({"status": "started"})


def test_postprocess_hook_forwards_when_not_cancelled(tmp_path):
    ev = Events()
    opts = _dl().build_opts(tmp_path, "mp3", ev)
    opts["postprocessor_hooks"][0]({"status": "started"})
    assert ev.log == [("pp", {"status": "started"})]


def test_logger_routes_merger_messages_and_ignores_debug_and_info(tmp_path):
    ev = Events()
    logger = _dl().build_opts(tmp_path, "compat", ev)["logger"]
    logger.debug("[debug] noise")
    logger.debug("[Merger] Merging formats into x.mp4")
    logger.debug("[ExtractAudio] Destination: x.m4a")
    logger.debug("[VideoConvertor] converting")
    logger.info("[info] something")
    logger.warning("careful")
    logger.error("ERROR: broken")
    assert ev.log == [("ffmpeg",), ("ffmpeg",), ("ffmpeg",), ("warning", "careful"), ("error", "ERROR: broken")]


class _FakeYDL:
    info = None
    processed = []

    def __init__(self, opts):
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download):
        assert download is False
        return _FakeYDL.info

    def process_ie_result(self, info, download):
        _FakeYDL.processed.append((info, download))


@pytest.fixture
def fake_ydl(monkeypatch):
    _FakeYDL.info = None
    _FakeYDL.processed = []
    monkeypatch.setattr(adapter.yt_dlp, "YoutubeDL", _FakeYDL)
    return _FakeYDL


def test_download_info_none_raises_runtime_error(fake_ydl, tmp_path):
    with pytest.raises(RuntimeError) as ei:
        _dl().download("https://example.com/v", tmp_path, "compat", Events())
    assert str(ei.value) == "Не удалось получить информацию о видео"
    assert fake_ydl.processed == []


def test_download_reports_info_then_processes_with_download_true(fake_ydl, tmp_path):
    ev = Events()
    fake_ydl.info = {"id": "1", "title": "T"}
    _dl().download("https://example.com/v", tmp_path, "compat", ev)
    assert ev.log == [("info", {"id": "1", "title": "T"})]
    assert fake_ydl.processed == [({"id": "1", "title": "T"}, True)]


def test_ytdlp_version_is_a_non_empty_string():
    v = ytdlp_version()
    assert isinstance(v, str) and v
