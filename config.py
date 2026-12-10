"""Settings for ytdl-server: ytdl.env next to the entry point (KEY=VALUE), environment variables win.

Layer: config. Exports: Settings (frozen dataclass), load_settings().
load_settings() copies ytdl.env into os.environ with setdefault (so a restarted process
inherits the same values) and parses every value once; no other module reads os.environ.
The entry point calls it and hands values to the parts it builds.
Easy to break: YTDL_ENV_FILE overrides the env file path (tests point it at a missing file).
"""
import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    download_dir: Path
    fallback_dir: Path          # used when download_dir's drive is missing / not writable
    max_parallel: int
    keep_days: float            # 0 = keep forever
    max_items: int              # playlist / multi-video tweet limit
    cookies_file: str
    deno_path: str              # empty = find deno in PATH
    ffmpeg_path: str            # empty = find ffmpeg in PATH
    update_on_start: bool
    log_file: str
    whisper_url: str            # empty = hide the "Распознать" button
    whisper_api_key: str
    whisper_formats: str        # empty = Whisper's default (md,srt)


def _load_env_file(path: Path, environ) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        environ.setdefault(k.strip(), v.strip().strip('"'))


def load_settings(base_dir: Path, environ=None) -> Settings:
    """Read ytdl.env (or YTDL_ENV_FILE) into environ, then build Settings from environ."""
    env = os.environ if environ is None else environ
    _load_env_file(Path(env.get("YTDL_ENV_FILE", base_dir / "ytdl.env")), env)
    return Settings(
        host=env.get("HOST", "0.0.0.0"),
        port=int(env.get("PORT", "9100")),
        download_dir=Path(env.get("DOWNLOAD_DIR", r"D:\Storage\Ytdl")),
        fallback_dir=Path(env.get("FALLBACK_DIR", base_dir / "downloads")),
        max_parallel=int(env.get("MAX_PARALLEL", "2")),
        keep_days=float(env.get("KEEP_DAYS", "7")),
        max_items=int(env.get("MAX_ITEMS", "30")),
        cookies_file=env.get("COOKIES_FILE", str(base_dir / "cookies.txt")),
        deno_path=env.get("DENO_PATH", ""),
        ffmpeg_path=env.get("FFMPEG_PATH", ""),
        update_on_start=env.get("UPDATE_ON_START", "1") == "1",
        log_file=env.get("LOG_FILE", str(base_dir / "ytdl.log")),
        whisper_url=env.get("WHISPER_URL", "http://127.0.0.1:9000").rstrip("/"),
        whisper_api_key=env.get("WHISPER_API_KEY", ""),
        whisper_formats=env.get("WHISPER_FORMATS", ""),
    )
