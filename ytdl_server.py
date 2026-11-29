"""
ytdl-server: local web UI for downloading videos from YouTube, X (Twitter)
and other sites supported by yt-dlp.

Open http://<PC-IP>:9100/ , paste a link, pick quality, download the file.

Settings: ytdl.env next to this file (KEY=VALUE), environment variables win.
"""
import os
import sys
import json
import time
import uuid
import shutil
import socket
import logging
import threading
import subprocess
from pathlib import Path
from logging.handlers import RotatingFileHandler
from concurrent.futures import ThreadPoolExecutor

BASE_DIR = Path(__file__).resolve().parent


# ---------------------------------------------------------------- config
def _load_env_file():
    path = Path(os.environ.get("YTDL_ENV_FILE", BASE_DIR / "ytdl.env"))
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"'))


_load_env_file()

HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "9100"))
DOWNLOAD_DIR = Path(os.environ.get("DOWNLOAD_DIR", r"D:\Storage\Ytdl"))
# used when DOWNLOAD_DIR is unavailable (drive D: missing / not writable)
FALLBACK_DIR = Path(os.environ.get("FALLBACK_DIR", BASE_DIR / "downloads"))
MAX_PARALLEL = int(os.environ.get("MAX_PARALLEL", "2"))
KEEP_DAYS = float(os.environ.get("KEEP_DAYS", "7"))           # 0 = keep forever
MAX_ITEMS = int(os.environ.get("MAX_ITEMS", "30"))            # playlist / multi-video tweet limit
COOKIES_FILE = os.environ.get("COOKIES_FILE", str(BASE_DIR / "cookies.txt"))
DENO_PATH = os.environ.get("DENO_PATH", "")                   # empty = find deno in PATH
FFMPEG_PATH = os.environ.get("FFMPEG_PATH", "")               # empty = find ffmpeg in PATH
UPDATE_ON_START = os.environ.get("UPDATE_ON_START", "1") == "1"
LOG_FILE = os.environ.get("LOG_FILE", str(BASE_DIR / "ytdl.log"))
PIP_SPEC = 'yt-dlp[default]'
# "Распознать" button: Whisper server on the same PC reads the downloaded file from disk
WHISPER_URL = os.environ.get("WHISPER_URL", "http://127.0.0.1:9000").rstrip("/")  # empty = hide the button
WHISPER_API_KEY = os.environ.get("WHISPER_API_KEY", "")
WHISPER_FORMATS = os.environ.get("WHISPER_FORMATS", "")       # empty = Whisper's default (md,srt)
MEDIA_EXT = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".mp3", ".m4a", ".opus", ".ogg", ".aac", ".wav", ".flac"}


def storage_dir():
    """Current storage folder: DOWNLOAD_DIR if its drive is present, else FALLBACK_DIR.
    Checked for every new download, so the server switches back when D: returns."""
    try:
        if Path(DOWNLOAD_DIR.anchor or "/").exists():
            DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
            return DOWNLOAD_DIR
    except OSError:
        pass
    FALLBACK_DIR.mkdir(parents=True, exist_ok=True)
    return FALLBACK_DIR


def jdir(job):
    return Path(job["dir"])


# ---------------------------------------------------------------- logging
log = logging.getLogger("ytdl")
log.setLevel(logging.INFO)
_fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
for _h in (logging.StreamHandler(sys.stdout),
           RotatingFileHandler(LOG_FILE, maxBytes=5_000_000, backupCount=3, encoding="utf-8")):
    _h.setFormatter(_fmt)
    log.addHandler(_h)


def pip_update_ytdlp(timeout=300):
    """pip install -U yt-dlp[default] (includes yt-dlp-ejs). Returns (ok, text)."""
    cmd = [sys.executable, "-m", "pip", "install", "-U", "--disable-pip-version-check", PIP_SPEC]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        out = (r.stdout + r.stderr).strip().splitlines()
        return r.returncode == 0, "\n".join(out[-5:])
    except Exception as e:  # noqa: BLE001
        return False, str(e)


# Update before importing yt_dlp, so the fresh version is loaded.
if UPDATE_ON_START and __name__ == "__main__":
    log.info("Updating yt-dlp on start...")
    ok, txt = pip_update_ytdlp()
    log.info("yt-dlp update %s: %s", "ok" if ok else "FAILED", txt.splitlines()[-1] if txt else "")

import yt_dlp  # noqa: E402
from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.responses import HTMLResponse, FileResponse  # noqa: E402
from pydantic import BaseModel  # noqa: E402

YTDLP_VERSION = yt_dlp.version.__version__

# ---------------------------------------------------------------- quality presets
# compat: H.264 + AAC in MP4 - plays everywhere (phone, TV, Telegram); YouTube gives H.264 up to 1080p
# max:    best available (4K, VP9/AV1, Opus) in MKV
QUALITY = {
    "compat": {"label": "MP4 до 1080p (открывается везде)",
               "opts": {"format": "bv*+ba/b", "format_sort": ["vcodec:h264", "res:1080", "acodec:m4a"],
                        "merge_output_format": "mp4"}},
    "720":    {"label": "MP4 до 720p (меньше размер)",
               "opts": {"format": "bv*+ba/b", "format_sort": ["vcodec:h264", "res:720", "acodec:m4a"],
                        "merge_output_format": "mp4"}},
    "max":    {"label": "Максимум (до 4K, MKV)",
               "opts": {"format": "bv*+ba/b", "merge_output_format": "mkv"}},
    "mp3":    {"label": "Только звук MP3",
               "opts": {"format": "ba/b",
                        "postprocessors": [{"key": "FFmpegExtractAudio",
                                            "preferredcodec": "mp3", "preferredquality": "192"}]}},
    "m4a":    {"label": "Только звук M4A (без перекодирования)",
               "opts": {"format": "ba[ext=m4a]/ba/b",
                        "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "m4a"}]}},
}
DEFAULT_QUALITY = "compat"
SKIP_EXT = {".part", ".ytdl", ".json", ".temp", ".tmp"}


# ---------------------------------------------------------------- jobs
class Cancelled(Exception):
    pass


JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()
EXECUTOR = ThreadPoolExecutor(max_workers=MAX_PARALLEL)


def _public(job):
    return {k: v for k, v in job.items() if not k.startswith("_")}


def _save(job):
    try:
        (jdir(job) / "job.json").write_text(
            json.dumps(_public(job), ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _update(job, **kw):
    with JOBS_LOCK:
        job.update(kw)


def _load_saved_jobs():
    dirs = []
    for root in (DOWNLOAD_DIR, FALLBACK_DIR):
        try:
            if root.is_dir():
                dirs += list(root.iterdir())
        except OSError:
            pass
    for d in dirs:
        f = d / "job.json"
        if not f.is_file():
            continue
        try:
            job = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        job["dir"] = str(d)
        if job.get("status") in ("queued", "running"):
            job.update(status="error", error="Сервер был перезапущен во время скачивания")
        job["files"] = [x for x in job.get("files", []) if (d / x["name"]).is_file()]
        tr = job.get("tr")
        if tr:
            tr["files"] = [x for x in tr.get("files", []) if (d / x["name"]).is_file()]
        JOBS[job["id"]] = job


def _ydl_opts(job):
    q = QUALITY.get(job["quality"], QUALITY[DEFAULT_QUALITY])
    opts = {
        "outtmpl": str(jdir(job) / "%(title).120B [%(id)s].%(ext)s"),
        "windowsfilenames": True,
        "noplaylist": True,          # youtube watch?v=..&list=.. -> only the video
        "playlistend": MAX_ITEMS,    # multi-video tweets / explicit playlists
        "progress_hooks": [lambda d: _progress(job, d)],
        "postprocessor_hooks": [lambda d: _pp_hook(job, d)],
        "logger": _YdlLogger(job),
        "noprogress": True,
        "retries": 5,
        "fragment_retries": 5,
        "concurrent_fragment_downloads": 4,
        "overwrites": True,
    }
    opts.update(json.loads(json.dumps(q["opts"])))  # deep copy
    if DENO_PATH:
        opts["js_runtimes"] = {"deno": {"path": DENO_PATH}}
    if FFMPEG_PATH:
        opts["ffmpeg_location"] = FFMPEG_PATH
    if COOKIES_FILE and Path(COOKIES_FILE).is_file():
        opts["cookiefile"] = COOKIES_FILE
    return opts


class _YdlLogger:
    def __init__(self, job):
        self.job = job

    def debug(self, msg):
        if msg.startswith("[debug]"):
            return
        if "[Merger]" in msg or "[ExtractAudio]" in msg or "[VideoConvertor]" in msg:
            _update(self.job, phase="Обработка ffmpeg")

    def info(self, msg):
        pass

    def warning(self, msg):
        log.warning("[%s] %s", self.job["id"], msg)
        with JOBS_LOCK:
            w = self.job.setdefault("warnings", [])
            if len(w) < 5 and msg not in w:
                w.append(msg)

    def error(self, msg):
        log.error("[%s] %s", self.job["id"], msg)


def _progress(job, d):
    if job.get("_cancel"):
        raise Cancelled()
    info = d.get("info_dict") or {}
    if d["status"] == "downloading":
        total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
        done = d.get("downloaded_bytes") or 0
        stream = "звук" if info.get("vcodec") == "none" else ("видео" if info.get("acodec") == "none" else "файл")
        item = ""
        if info.get("playlist_index") and info.get("n_entries"):
            item = f" {info['playlist_index']}/{info['n_entries']}"
        _update(job, status="running", phase=f"Скачивание: {stream}{item}",
                percent=round(done * 100 / total, 1) if total else None,
                speed=d.get("speed"), eta=d.get("eta"),
                title=job.get("title") or info.get("title"))
    elif d["status"] == "finished":
        _update(job, percent=100, speed=None, eta=None)


def _pp_hook(job, d):
    if job.get("_cancel"):
        raise Cancelled()
    if d["status"] == "started":
        _update(job, phase="Обработка ffmpeg", percent=None)


def _collect_files(job):
    d = jdir(job)
    if not d.is_dir():
        return []
    files = []
    for p in sorted(d.iterdir()):
        if p.is_file() and p.suffix.lower() not in SKIP_EXT and not p.name.endswith(".part"):
            files.append({"name": p.name, "size": p.stat().st_size})
    return files


def run_job(job):
    if job.get("_cancel"):
        return
    jid = job["id"]
    _update(job, status="running", phase="Получение информации", started=time.time())
    log.info("[%s] start %s (%s)", jid, job["url"], job["quality"])
    try:
        with yt_dlp.YoutubeDL(_ydl_opts(job)) as ydl:
            info = ydl.extract_info(job["url"], download=False)
            if info is None:
                raise RuntimeError("Не удалось получить информацию о видео")
            title = info.get("title") or info.get("id")
            _update(job, title=title, thumbnail=info.get("thumbnail"),
                    extractor=info.get("extractor_key"), duration=info.get("duration"))
            ydl.process_ie_result(info, download=True)
        files = _collect_files(job)
        if not files:
            raise RuntimeError("Файл не появился после скачивания")
        _update(job, status="done", phase="Готово", percent=100, files=files, finished=time.time())
        log.info("[%s] done: %s", jid, ", ".join(f["name"] for f in files))
    except Cancelled:
        _update(job, status="cancelled", phase="Отменено")
        log.info("[%s] cancelled", jid)
    except Exception as e:  # noqa: BLE001
        msg = str(e).replace("\x1b[0;31m", "").replace("\x1b[0m", "")
        if msg.startswith("ERROR: "):
            msg = msg[7:]
        msg = msg.split("; please report this issue")[0]
        _update(job, status="error", phase="Ошибка", error=msg[:600], files=_collect_files(job))
        log.error("[%s] failed: %s", jid, msg)
    finally:
        _save(job)
        if job["status"] == "cancelled":
            shutil.rmtree(jdir(job), ignore_errors=True)


def _cleanup_loop():
    while True:
        if KEEP_DAYS > 0:
            cutoff = time.time() - KEEP_DAYS * 86400
            for jid, job in list(JOBS.items()):
                if (job["status"] in ("done", "error", "cancelled") and job.get("created", 0) < cutoff
                        and not _tr_active(job)  # Whisper still needs the file
                        and jdir(job).is_dir()):  # skip if the drive is offline
                    shutil.rmtree(jdir(job), ignore_errors=True)
                    with JOBS_LOCK:
                        JOBS.pop(jid, None)
                    log.info("[%s] removed (older than %s days)", jid, KEEP_DAYS)
        time.sleep(3600)


# ---------------------------------------------------------------- transcription via Whisper server
# job["tr"] = {status: queued|running|done|error, progress, ahead, wids: [Whisper job ids],
#              files: [{name, size}] (transcripts in the job folder), error, note}
class WhisperError(Exception):
    pass


def _whisper(method, path, body=None, timeout=15):
    import urllib.request
    import urllib.error
    req = urllib.request.Request(WHISPER_URL + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    if WHISPER_API_KEY:
        req.add_header("Authorization", f"Bearer {WHISPER_API_KEY}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode("utf-8")).get("detail")
        except Exception:  # noqa: BLE001
            detail = None
        raise WhisperError(f"Whisper {e.code}: {detail or e.reason}") from None
    except (urllib.error.URLError, OSError) as e:
        raise WhisperError(f"Whisper-сервер недоступен ({WHISPER_URL}): {getattr(e, 'reason', e)}") from None


def _tr_active(job):
    return (job.get("tr") or {}).get("status") in ("queued", "running")


def _media_files(job):
    return [f["name"] for f in job.get("files") or [] if Path(f["name"]).suffix.lower() in MEDIA_EXT]


def start_transcription(job):
    names = _media_files(job)
    if not names:
        raise HTTPException(400, "Нет аудио или видео для распознавания")
    wids = []
    for name in names:
        body = {"path": str(jdir(job) / name), "output_dir": str(jdir(job)), "overwrite": True}
        if WHISPER_FORMATS:
            body["formats"] = WHISPER_FORMATS
        try:
            res = _whisper("POST", "/v1/local/transcribe", body)
        except WhisperError as e:
            raise HTTPException(502, str(e)) from None
        wids += [j["id"] for j in res.get("jobs", [])]
    _update(job, tr={"status": "queued", "progress": 0, "ahead": None, "wids": wids, "files": [],
                     "error": None, "note": None, "started": time.time()})
    _save(job)
    log.info("[%s] transcription queued in Whisper: %s", job["id"], ", ".join(wids))


def _poll_transcription(job, queue_list):
    tr = job["tr"]
    states = []
    for wid in tr["wids"]:
        try:
            states.append(_whisper("GET", f"/v1/jobs/{wid}"))
        except WhisperError as e:
            if " 404:" in str(e):
                states.append({"status": "error", "error": "Задача пропала из Whisper (сервер перезапускался?)"
                                                           " — нажмите «Распознать» ещё раз"})
            else:
                _update(job, tr=dict(tr, note=str(e)))  # Whisper is down/restarting: keep waiting
                return
    new = dict(tr, note=None)
    errors = [s.get("error") or "ошибка" for s in states if s["status"] == "error"]
    if all(s["status"] in ("done", "error") for s in states):
        files = []
        for s in states:
            for p in s.get("outputs") or []:
                p = Path(p)
                if p.is_file():
                    files.append({"name": p.name, "size": p.stat().st_size})
        new.update(status="error" if errors and not files else "done", progress=100, ahead=None,
                   files=files, error="; ".join(errors)[:600] or None, finished=time.time())
        log.info("[%s] transcription %s: %s", job["id"], new["status"],
                 ", ".join(f["name"] for f in files) or new["error"])
    elif any(s["status"] == "running" for s in states):
        new.update(status="running", ahead=None,
                   progress=round(sum(s.get("progress") or 0 for s in states) / len(states)))
    else:
        first = min(s["created"] for s in states)
        new.update(status="queued", ahead=sum(1 for q in queue_list
                                              if q["status"] in ("queued", "running") and q["created"] < first
                                              and q["id"] not in tr["wids"]))
    changed = new["status"] != tr["status"]
    _update(job, tr=new)
    if changed:
        _save(job)


def _transcription_loop():
    while True:
        time.sleep(3)
        active = [j for j in list(JOBS.values()) if _tr_active(j)]
        if not active:
            continue
        queue_list = []
        if any(j["tr"]["status"] == "queued" for j in active):
            try:
                queue_list = _whisper("GET", "/v1/jobs")
            except WhisperError:
                pass
        for job in active:
            try:
                _poll_transcription(job, queue_list)
            except Exception:  # noqa: BLE001
                log.exception("[%s] transcription poll failed", job["id"])


# ---------------------------------------------------------------- API
app = FastAPI(title="ytdl-server")


class NewJob(BaseModel):
    url: str
    quality: str = DEFAULT_QUALITY


@app.get("/", response_class=HTMLResponse)
def index():
    opts = "".join(f'<option value="{k}">{v["label"]}</option>' for k, v in QUALITY.items())
    return (WEB_PAGE.replace("{{OPTIONS}}", opts).replace("{{VERSION}}", YTDLP_VERSION)
            .replace("{{WHISPER}}", "true" if WHISPER_URL else "false"))


@app.post("/api/jobs")
def create_job(req: NewJob):
    url = req.url.strip()
    if not url.lower().startswith(("http://", "https://")):
        raise HTTPException(400, "Нужна ссылка, начинающаяся с http:// или https://")
    if req.quality not in QUALITY:
        raise HTTPException(400, f"Неизвестное качество: {req.quality}")
    jid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    d = storage_dir() / jid
    d.mkdir(parents=True)
    job = {"id": jid, "dir": str(d), "url": url, "quality": req.quality, "status": "queued", "phase": "В очереди",
           "percent": None, "title": None, "files": [], "created": time.time()}
    with JOBS_LOCK:
        JOBS[jid] = job
    _save(job)
    EXECUTOR.submit(run_job, job)
    return _public(job)


@app.get("/api/jobs")
def list_jobs():
    with JOBS_LOCK:
        jobs = [_public(j) for j in JOBS.values()]
    return sorted(jobs, key=lambda j: j["created"], reverse=True)


def _get(jid):
    job = JOBS.get(jid)
    if not job:
        raise HTTPException(404, "Задача не найдена")
    return job


@app.get("/api/jobs/{jid}/file/{n}")
def get_file(jid: str, n: int):
    job = _get(jid)
    files = job.get("files") or []
    if n < 0 or n >= len(files):
        raise HTTPException(404, "Файл не найден")
    path = jdir(job) / files[n]["name"]
    if not jdir(job).is_dir():
        raise HTTPException(503, f"Папка недоступна (диск отключён?): {jdir(job)}")
    if not path.is_file():
        raise HTTPException(404, "Файл удалён")
    return FileResponse(path, filename=files[n]["name"], media_type="application/octet-stream")


@app.post("/api/jobs/{jid}/transcribe")
def transcribe_job(jid: str):
    """Send the downloaded file(s) to the Whisper server; transcripts land in the same folder."""
    if not WHISPER_URL:
        raise HTTPException(400, "Распознавание выключено (WHISPER_URL пуст)")
    job = _get(jid)
    if job["status"] != "done":
        raise HTTPException(409, "Файл ещё не скачан")
    if _tr_active(job):
        raise HTTPException(409, "Уже распознаётся")
    if not jdir(job).is_dir():
        raise HTTPException(503, f"Папка недоступна (диск отключён?): {jdir(job)}")
    start_transcription(job)
    return _public(job)


@app.get("/api/jobs/{jid}/tr/{n}")
def get_transcript(jid: str, n: int):
    job = _get(jid)
    files = (job.get("tr") or {}).get("files") or []
    if n < 0 or n >= len(files):
        raise HTTPException(404, "Файл не найден")
    path = jdir(job) / files[n]["name"]
    if not path.is_file():
        raise HTTPException(404, "Файл удалён")
    return FileResponse(path, filename=files[n]["name"], media_type="text/plain; charset=utf-8")


@app.delete("/api/jobs/{jid}")
def delete_job(jid: str):
    job = _get(jid)
    if job["status"] in ("queued", "running"):
        _update(job, _cancel=True)
        if job["status"] == "queued":
            _update(job, status="cancelled", phase="Отменено")
            shutil.rmtree(jdir(job), ignore_errors=True)
        return {"ok": True, "cancelled": True}
    shutil.rmtree(jdir(job), ignore_errors=True)
    with JOBS_LOCK:
        JOBS.pop(jid, None)
    return {"ok": True}


@app.post("/api/update")
def update_ytdlp():
    """Update yt-dlp and restart the server process (if nothing is downloading)."""
    busy = any(j["status"] in ("queued", "running") for j in JOBS.values())
    if busy:
        raise HTTPException(409, "Идут скачивания — обновите после их завершения")
    ok, txt = pip_update_ytdlp()
    log.info("manual yt-dlp update %s: %s", ok, txt)
    if not ok:
        raise HTTPException(500, "Обновление не удалось: " + txt[-300:])
    threading.Thread(target=_restart_self, daemon=True).start()
    return {"ok": True, "output": txt, "restarting": True}


def _restart_self():
    time.sleep(1.0)
    log.info("Restarting server process...")
    env = dict(os.environ, UPDATE_ON_START="0")
    flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0  # DETACHED_PROCESS | NEW_PROCESS_GROUP
    subprocess.Popen([sys.executable, str(Path(__file__).resolve())], cwd=str(BASE_DIR), env=env,
                     creationflags=flags, close_fds=True)
    os._exit(0)


@app.get("/health")
def health():
    deno = DENO_PATH or shutil.which("deno")
    ffmpeg = FFMPEG_PATH or shutil.which("ffmpeg")
    return {"ok": True, "yt_dlp": YTDLP_VERSION, "deno": deno, "ffmpeg": ffmpeg,
            "cookies": bool(COOKIES_FILE and Path(COOKIES_FILE).is_file()),
            "download_dir": str(DOWNLOAD_DIR), "fallback_dir": str(FALLBACK_DIR),
            "storage_now": str(storage_dir()), "whisper_url": WHISPER_URL or None,
            "active": sum(j["status"] in ("queued", "running") for j in JOBS.values())}


# ---------------------------------------------------------------- web page
WEB_PAGE = r"""<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Скачать видео</title>
<style>
:root{--bg:#f4f4f2;--card:#fff;--text:#1d1d1b;--muted:#6f6f6a;--line:#e3e3de;--acc:#2f6fed;--err:#c0392b;--ok:#1e8e3e}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--card:#20201f;--text:#ececea;--muted:#9a9a94;--line:#33332f;--acc:#6b9bff;--err:#ff7b6b;--ok:#5cc47a}}
*{box-sizing:border-box}body{margin:0;font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif;background:var(--bg);color:var(--text)}
main{max-width:760px;margin:0 auto;padding:20px 14px 60px}
h1{font-size:20px;margin:6px 0 14px}
form{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px;display:grid;gap:10px}
input,select,button{font:inherit;border-radius:8px;border:1px solid var(--line);padding:10px 12px;background:var(--bg);color:var(--text)}
.row{display:flex;gap:10px;flex-wrap:wrap}.row select{flex:1;min-width:200px}
button{cursor:pointer}button.primary{background:var(--acc);border-color:var(--acc);color:#fff;font-weight:600;min-width:130px}
#msg{color:var(--err);min-height:1em;font-size:14px}
.job{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px;margin-top:12px;display:flex;gap:12px}
.job img{width:120px;height:68px;object-fit:cover;border-radius:6px;flex:none;background:var(--line)}
.body{flex:1;min-width:0}.title{font-weight:600;overflow-wrap:anywhere}
.meta{color:var(--muted);font-size:13px;overflow-wrap:anywhere}
.bar{height:6px;background:var(--line);border-radius:3px;overflow:hidden;margin:8px 0 4px}
.bar>i{display:block;height:100%;background:var(--acc);width:0;transition:width .4s}
.bar.ind>i{width:30%;animation:ind 1.2s infinite linear}@keyframes ind{from{margin-left:-30%}to{margin-left:100%}}
.err{color:var(--err);font-size:13px;white-space:pre-wrap;overflow-wrap:anywhere}
.files a{display:inline-block;margin:6px 8px 0 0;padding:7px 12px;border-radius:8px;background:var(--ok);color:#fff;text-decoration:none;font-weight:600;font-size:14px}
.files a.tr{background:#7b5cd6}
.files button.tr{margin:6px 8px 0 0;padding:6px 12px;font-size:14px;font-weight:600;border-color:#7b5cd6;color:#7b5cd6;background:none}
.trs{font-size:13px;color:var(--muted);margin-top:6px;overflow-wrap:anywhere}
.x{background:none;border:none;color:var(--muted);padding:2px 6px;font-size:18px;align-self:flex-start}
footer{margin-top:24px;color:var(--muted);font-size:13px;display:flex;gap:12px;align-items:center;flex-wrap:wrap}
footer button{padding:5px 10px;font-size:13px}
@media (max-width:520px){.job img{width:84px;height:48px}}
</style></head><body><main>
<h1>Скачать видео — YouTube, X и др.</h1>
<form id="f">
  <input id="url" type="url" placeholder="Вставьте ссылку: youtube.com/…, youtu.be/…, x.com/…" required autocomplete="off">
  <div class="row"><select id="q">{{OPTIONS}}</select><button class="primary">Скачать</button></div>
  <div id="msg"></div>
</form>
<div id="jobs"></div>
<footer><span>yt-dlp {{VERSION}}</span><button id="upd" type="button">Обновить yt-dlp</button><span id="updmsg"></span></footer>
</main>
<script>
const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const size=b=>b>=1073741824?(b/1073741824).toFixed(2)+' ГБ':b>=1048576?(b/1048576).toFixed(1)+' МБ':Math.round(b/1024)+' КБ';
const dur=s=>{if(!s)return'';s=Math.round(s);const h=Math.floor(s/3600),m=Math.floor(s%3600/60),x=s%60;return(h?h+':'+String(m).padStart(2,'0'):m)+':'+String(x).padStart(2,'0')};
const qs=new URLSearchParams(location.search);
let saved=null;try{saved=localStorage.getItem('q')}catch(e){}
if(qs.get('q'))$('#q').value=qs.get('q');else if(saved)$('#q').value=saved;
$('#q').onchange=()=>{try{localStorage.setItem('q',$('#q').value)}catch(e){}};

async function add(url,quality){
  $('#msg').textContent='';
  const r=await fetch('/api/jobs',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url,quality})});
  if(!r.ok){const e=await r.json().catch(()=>({}));$('#msg').textContent=e.detail||('Ошибка '+r.status);return false}
  load();return true;
}
$('#f').onsubmit=async e=>{e.preventDefault();if(await add($('#url').value,$('#q').value))$('#url').value=''};
// paste a link -> start immediately
$('#url').addEventListener('paste',()=>setTimeout(()=>{const v=$('#url').value.trim();if(/^https?:\/\/\S+$/.test(v))$('#f').requestSubmit()},50));
// /?url=...&q=... (bookmarklet / iPhone Shortcuts / Android share)
if(qs.get('url')){add(qs.get('url'),$('#q').value);history.replaceState(null,'','/')}

function render(jobs){
  $('#jobs').innerHTML=jobs.map(j=>{
    const active=j.status==='running'||j.status==='queued';
    const pct=j.percent;
    const bar=active?`<div class="bar ${pct==null?'ind':''}"><i style="width:${pct??30}%"></i></div>`:'';
    const sp=j.speed?` · ${size(j.speed)}/с`:'';const eta=j.eta?` · осталось ${dur(j.eta)}`:'';
    const status=active?`${esc(j.phase)}${pct!=null?' · '+pct+'%':''}${sp}${eta}`:
      j.status==='done'?'Готово':j.status==='cancelled'?'Отменено':'Ошибка';
    const files=(j.files||[]).map((f,i)=>`<a href="/api/jobs/${j.id}/file/${i}" download>⬇ ${esc(f.name.split('.').pop().toUpperCase())} · ${size(f.size)}</a>`).join('');
    return `<div class="job">${j.thumbnail?`<img src="${esc(j.thumbnail)}" referrerpolicy="no-referrer" alt="">`:''}
      <div class="body"><div class="title">${esc(j.title||j.url)}</div>
      <div class="meta">${esc(j.extractor||'')}${j.duration?' · '+dur(j.duration):''} · ${status}</div>
      ${bar}${j.error?`<div class="err">${esc(j.error)}</div>`:''}<div class="files">${files}${trPart(j)}</div>${trStatus(j)}</div>
      <button class="x" title="${active?'Отменить':'Удалить с сервера'}" onclick="del('${j.id}')">✕</button></div>`}).join('');
}
// "Распознать": send the downloaded file to the Whisper server on the same PC
const WHISPER={{WHISPER}};
const MEDIA=/\.(mp4|mkv|webm|mov|m4v|mp3|m4a|opus|ogg|aac|wav|flac)$/i;
const trActive=j=>j.tr&&(j.tr.status==='queued'||j.tr.status==='running');
function trPart(j){
  if(!WHISPER||j.status!=='done'||!(j.files||[]).some(f=>MEDIA.test(f.name)))return'';
  const t=j.tr;
  const links=(t&&t.files||[]).map((f,i)=>`<a class="tr" href="/api/jobs/${j.id}/tr/${i}" download>📝 ${esc(f.name.split('.').pop().toUpperCase())} · ${size(f.size)}</a>`).join('');
  if(trActive(j))return links;
  const again=t&&(t.status==='done'||t.status==='error');
  return links+`<button class="tr" type="button" title="Распознать речь на Whisper-сервере" onclick="tr('${j.id}',this)">${again?'↻ Распознать заново':'📝 Распознать'}</button>`;
}
function trStatus(j){
  const t=j.tr;if(!t)return'';
  let s='';
  if(t.status==='queued')s='Распознавание: в очереди Whisper'+(t.ahead?` (перед ним задач: ${t.ahead})`:'');
  else if(t.status==='running')s=`Распознавание: ${t.progress||0}%`;
  else if(t.status==='error')return`<div class="err">Распознавание: ${esc(t.error||'ошибка')}</div>`;
  else if(t.error)s='Распознано частично: '+esc(t.error);
  if(t.note)s+=(s?' · ':'')+esc(t.note);
  return s?`<div class="trs">${s}</div>`:'';
}
async function tr(id,btn){
  btn.disabled=true;btn.textContent='Отправляю…';
  const r=await fetch('/api/jobs/'+id+'/transcribe',{method:'POST'});
  if(!r.ok){const e=await r.json().catch(()=>({}));alert(e.detail||('Ошибка '+r.status))}
  load();
}
async function del(id){
  const j=lastJobs.find(x=>x.id===id);
  if(j&&trActive(j)&&!confirm('Файл ещё в очереди на распознавание. Удалить всё равно?'))return;
  await fetch('/api/jobs/'+id,{method:'DELETE'});load()}
let lastJobs=[];
let timer;
async function load(){
  clearTimeout(timer);
  try{const r=await fetch('/api/jobs');const jobs=await r.json();lastJobs=jobs;render(jobs);
    timer=setTimeout(load,jobs.some(j=>j.status==='running'||j.status==='queued')?1500:jobs.some(trActive)?4000:10000)}
  catch(e){timer=setTimeout(load,5000)}
}
$('#upd').onclick=async()=>{
  $('#updmsg').textContent='Обновляю…';
  const r=await fetch('/api/update',{method:'POST'});const d=await r.json().catch(()=>({}));
  if(!r.ok){$('#updmsg').textContent=d.detail||'Ошибка';return}
  $('#updmsg').textContent='Обновлено, сервер перезапускается…';setTimeout(()=>location.reload(),8000);
};
load();
</script></body></html>"""


# ---------------------------------------------------------------- main
def _wait_port_free(port, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        with socket.socket() as s:
            try:
                s.bind((HOST, port))
                return
            except OSError:
                time.sleep(1)


_load_saved_jobs()
threading.Thread(target=_cleanup_loop, daemon=True).start()
threading.Thread(target=_transcription_loop, daemon=True).start()

if __name__ == "__main__":
    import uvicorn
    _wait_port_free(PORT)
    log.info("ytdl-server on http://%s:%s  yt-dlp %s  deno=%s  ffmpeg=%s  storage=%s", HOST, PORT, YTDLP_VERSION,
             DENO_PATH or shutil.which("deno"), FFMPEG_PATH or shutil.which("ffmpeg"), storage_dir())
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
