# ytdl-server — download YouTube and X videos through a web page on your home network

Open `http://192.168.x.x:9100/` on any device at home, paste a link, get the file.
yt-dlp inside: besides YouTube and X it handles Instagram, TikTok, Vimeo, Reddit and ~1800 other sites.

*Self-hosted web UI for yt-dlp on a Windows PC: paste a link on any device in your home network, get the video or audio file; optional one-click transcription via a local [Whisper server](https://github.com/Urazov-dev/whisper_server).*

The web page itself is in Russian; button names below are given as they appear on it, with a translation.

## Features

- **One page for every device**: phone, tablet, laptop. Nothing to install, only a browser.
- **Choice of quality**: MP4 up to 1080p (H.264 + AAC, plays everywhere), MP4 up to 720p, maximum (up to 4K, MKV), audio only as MP3 or M4A.
- **Queue and progress**: several downloads at once, speed, time left, cancel. The list survives a server restart.
- **Playlists and tweets with several videos** (up to `MAX_ITEMS`). A `watch?v=…&list=…` link downloads only the video itself.
- **Shortcuts**: `http://<IP>:9100/?url=<link>` for "Share" on iPhone/Android or for a bookmarklet.
- **📝 Распознать (Transcribe)**: one button sends the downloaded file to the [Whisper server](https://github.com/Urazov-dev/whisper_server) on the same PC. The `.md`/`.srt` text appears next to the video.
- **Storage with a fallback**: `D:\Storage\Ytdl`; without drive D: the `downloads` folder next to the server; files are deleted after `KEEP_DAYS` days.
- **Windows service**: a Task Scheduler task that starts with the PC without logon; yt-dlp is updated on every start and by a button on the page.
- **Cookies** (`cookies.txt`) help with 18+ videos, private accounts and the "confirm you're not a bot" check (no guarantee).

Requirements: Windows 10/11, Python 3 (the same one the Whisper server uses), ffmpeg on PATH. The installer adds Deno (yt-dlp needs it for YouTube) itself.

## Install (once)

Python and ffmpeg must be on PATH (already there for Whisper). The script installs Deno itself through winget.

1. Download into `C:\Projects\ytdl-server\`: `git clone https://github.com/Urazov-dev/ytdl_server.git C:\Projects\ytdl-server` (or unpack the archive).
2. PowerShell **as administrator**:
   ```powershell
   cd C:\Projects\ytdl-server
   Get-ChildItem *.ps1 | Unblock-File
   .\ytdl_service.ps1 install
   ```
   The script installs `yt-dlp[default]`, `fastapi`, `uvicorn` and Deno, writes their paths to `ytdl.env`,
   creates the Task Scheduler task `YtdlServer` (starts with Windows without logon),
   opens TCP 9100 for the local network and Tailscale, and starts the server.
3. Open the address from the output, e.g. `http://192.168.x.x:9100/`.

## Usage

- Paste a link, choose the quality and press «Скачать» (Download) or Enter.
- Quality (the browser remembers the choice):
  | Option | Result |
  |---|---|
  | MP4 до 1080p (up to 1080p) | H.264 + AAC, plays everywhere (phone, TV, Telegram) — default |
  | MP4 до 720p (up to 720p) | the same, smaller |
  | Максимум (maximum) | up to 4K, VP9/AV1, MKV container |
  | MP3 / M4A | audio only |
- The «⬇ MP4 · 120 МБ» button sends the file to the browser. The files also stay on the PC in `D:\Storage\Ytdl\<id>\`.
  Without drive D they go to `C:\Projects\ytdl-server\downloads\`; the check runs on every new download,
  so once the drive is back the server writes to D again. Files on a disconnected drive
  are not served (error «Папка недоступна», folder unavailable), are not removed by the cleanup and show up again after `restart`.
- **📝 Распознать (Transcribe)** sends the downloaded file to the Whisper server on the same PC (`C:\Projects\whisper-server`, port 9000).
  The file is not downloaded again: Whisper reads it from disk. The card shows "in the Whisper queue (N jobs ahead)"
  and the percentage; then purple **📝 MD / 📝 SRT** buttons with the text appear. The texts are in the same folder as the video.
  Whisper runs jobs one by one: if it is busy with a large batch, the file waits for it to finish.
  **↻ Распознать заново (Transcribe again)** overwrites the texts. Restarting ytdl-server does not interrupt a transcription.
- ✕ cancels a download or deletes the file from the server. Files are deleted by themselves after `KEEP_DAYS` days
  (together with their texts; a file waiting for transcription is not deleted).
- The link `http://192.168.x.x:9100/?url=<link>` adds a download at once — use it for an
  iPhone shortcut ("Share" → the shortcut opens this URL) or for a bookmarklet:
  ```
  javascript:location='http://192.168.x.x:9100/?url='+encodeURIComponent(location.href)
  ```

## Management

```powershell
.\ytdl_service.ps1 status     # task, process, yt-dlp version, deno/ffmpeg, addresses
.\ytdl_service.ps1 restart    # after editing ytdl.env
.\ytdl_service.ps1 log        # live log
.\ytdl_service.ps1 update     # update yt-dlp by hand
.\ytdl_service.ps1 uninstall
```
yt-dlp is updated on every server start (`UPDATE_ON_START=1`) and by the «Обновить yt-dlp» (Update yt-dlp) button at the bottom of the page.
YouTube often breaks downloading — update first.

## Settings — `ytdl.env`

`PORT`, `DOWNLOAD_DIR` (`D:\Storage\Ytdl`), `FALLBACK_DIR` (`C:\Projects\ytdl-server\downloads`), `KEEP_DAYS`, `MAX_PARALLEL`, `MAX_ITEMS`, `UPDATE_ON_START`, `COOKIES_FILE`, `DENO_PATH`, `FFMPEG_PATH`,
`WHISPER_URL` (`http://127.0.0.1:9000`; empty — no Transcribe button), `WHISPER_API_KEY` (if `API_KEY` is set in `whisper.env`), `WHISPER_FORMATS` (default `md,srt`).
On a new install `install` creates `ytdl.env` from `ytdl.env.example` itself.

## If downloading fails

| Error | What to do |
|---|---|
| `Sign in to confirm you're not a bot` / `age-restricted` | put YouTube cookies into `C:\Projects\ytdl-server\cookies.txt` (the "Get cookies.txt LOCALLY" extension, Netscape format), `restart` |
| X: `No video could be found` / `NSFW` / private account | the same — x.com cookies in `cookies.txt` (one file may hold cookies of both sites) |
| `No supported JavaScript runtime` / `n challenge solving failed` | check `deno` in `status`; `winget install DenoLand.Deno`, then `install` again |
| `ffmpeg not found` / `Postprocessing` | ffmpeg on PATH or `FFMPEG_PATH` in `ytdl.env` |
| Any other YouTube error | `.\ytdl_service.ps1 update` |
| «Whisper-сервер недоступен» (Whisper server unavailable) | Whisper is not running: `C:\Projects\whisper-server\whisper_service.ps1 status`; the address is `WHISPER_URL` |
| «Задача пропала из Whisper» (job vanished from Whisper) | Whisper was restarted and its queue was lost — press Transcribe again |
| The page does not open on a phone | `status` → is the server running? `firewall` as administrator; the phone is on the same network |
| `not digitally signed` | `Get-ChildItem *.ps1 \| Unblock-File` |

Cookies are a login to your account: keep the file on this PC only. Better take cookies of a secondary account.

## How it works

FastAPI + yt-dlp as a library. `ytdl_server.py` is the entry point (the service starts it); it wires
the modules: `config.py` (settings), `api.py` (HTTP routes), `jobs/` (job registry, `job.json` storage, lifecycle),
`download/` (quality presets, yt-dlp adapter, job runner), `transcribe/` (Whisper client and polling),
`update/` (pip update and restart), `web/` (the page, `page.html`, with its styles; the look is described in `DESIGN.md`), `health.py`. A queue (`MAX_PARALLEL` threads), progress through
progress hooks, each download in its own folder `<storage>\<id>\` (path in the job's `dir` field) with `job.json` (the list survives a restart).
Endpoints: `GET /`, `POST /api/jobs {url, quality}`, `GET /api/jobs`, `GET /api/jobs/{id}/file/{n}`,
`POST /api/jobs/{id}/transcribe`, `GET /api/jobs/{id}/tr/{n}`, `DELETE /api/jobs/{id}`, `POST /api/update`, `GET /health`.

Transcription: `POST /api/jobs/{id}/transcribe` calls Whisper's `POST /v1/local/transcribe {path, output_dir=job folder, overwrite}`
and stores the Whisper job ids in the `tr` field (in `job.json`). A background thread polls `GET /v1/jobs/{id}` every 3 s
(and `GET /v1/jobs` for the place in the queue) and, when done, writes the names and sizes of the `.md`/`.srt` files to `tr.files`.
