# ytdl-server — скачивание видео с YouTube и X через веб-страницу в локальной сети

Открываешь `http://192.168.x.x:9100/` с любого устройства дома, вставляешь ссылку, получаешь файл.
Внутри yt-dlp: кроме YouTube и X работают Instagram, TikTok, Vimeo, Reddit и ещё ~1800 сайтов.

*Self-hosted web UI for yt-dlp on a Windows PC: paste a link on any device in your home network, get the video or audio file; optional one-click transcription via a local [Whisper server](https://github.com/Urazov-dev/whisper_server).*

## Возможности

- **Одна страница для всех устройств**: телефон, планшет, ноутбук. Ничего ставить не нужно, только браузер.
- **Качество на выбор**: MP4 до 1080p (H.264 + AAC, открывается везде), MP4 до 720p, максимум (до 4K, MKV), только звук MP3 или M4A.
- **Очередь и прогресс**: несколько скачиваний одновременно, скорость, оставшееся время, отмена. Список переживает перезапуск сервера.
- **Плейлисты и твиты с несколькими видео** (до `MAX_ITEMS`). Ссылка `watch?v=…&list=…` качает только само видео.
- **Быстрые команды**: `http://<IP>:9100/?url=<ссылка>` для «Поделиться» на iPhone/Android или для закладки-букмарклета.
- **📝 Распознать**: скачанный файл одной кнопкой уходит в [Whisper-сервер](https://github.com/Urazov-dev/whisper_server) на этом же ПК. Текст `.md`/`.srt` появляется рядом с видео.
- **Хранилище с запасным вариантом**: `D:\Storage\Ytdl`, без диска D: — папка `downloads` рядом с сервером; автоудаление через `KEEP_DAYS` дней.
- **Служба Windows**: задача Планировщика, старт вместе с ПК без входа в систему; yt-dlp обновляется при каждом старте и кнопкой на странице.
- **Cookies** (`cookies.txt`) помогают с роликами 18+, закрытыми аккаунтами и проверкой «вы не бот» (обход не гарантирован).

Нужно: Windows 10/11, Python 3 (используется тот же, что у Whisper-сервера), ffmpeg в PATH. Deno (нужен yt-dlp для YouTube) установщик поставит сам.

## Установка (один раз)

Нужно: Python и ffmpeg в PATH (уже стоят для Whisper). Deno скрипт поставит сам через winget.

1. Скачать в `C:\Projects\ytdl-server\`: `git clone https://github.com/Urazov-dev/ytdl_server.git C:\Projects\ytdl-server` (или распаковать архив).
2. PowerShell **от администратора**:
   ```powershell
   cd C:\Projects\ytdl-server
   Get-ChildItem *.ps1 | Unblock-File
   .\ytdl_service.ps1 install
   ```
   Скрипт ставит `yt-dlp[default]`, `fastapi`, `uvicorn`, Deno, прописывает пути в `ytdl.env`,
   создаёт задачу Планировщика `YtdlServer` (старт вместе с Windows без входа в систему),
   открывает TCP 9100 для локальной сети и Tailscale и запускает сервер.
3. Открыть адрес из вывода, например `http://192.168.x.x:9100/`.

## Работа

- Вставить ссылку, выбрать качество и нажать «Скачать» (или Enter).
- Качество (выбор запоминается в браузере):
  | Пункт | Что получится |
  |---|---|
  | MP4 до 1080p | H.264 + AAC, открывается везде (телефон, ТВ, Telegram) — по умолчанию |
  | MP4 до 720p | то же, меньше размер |
  | Максимум | до 4K, VP9/AV1, контейнер MKV |
  | MP3 / M4A | только звук |
- Кнопка «⬇ MP4 · 120 МБ» отдаёт файл в браузер. Файлы также лежат на ПК в `D:\Storage\Ytdl\<id>\`.
  Если диска D нет — в `C:\Projects\ytdl-server\downloads\`; проверка идёт при каждом новом скачивании,
  так что после возвращения диска сервер сам снова пишет на D. Файлы на отключённом диске
  не отдаются (ошибка «Папка недоступна»), не удаляются автоочисткой и снова видны после `restart`.
- **📝 Распознать** — отправляет скачанный файл в Whisper-сервер на этом же ПК (`C:\Projects\whisper-server`, порт 9000).
  Файл не качается второй раз: Whisper читает его с диска. Под карточкой видно «в очереди Whisper (перед ним задач: N)»
  и проценты; потом появляются фиолетовые кнопки **📝 MD / 📝 SRT** с текстом. Тексты лежат в той же папке, что и видео.
  Whisper обрабатывает задачи по очереди: если он занят большой пачкой, файл ждёт её окончания.
  **↻ Распознать заново** перезаписывает тексты. Перезапуск ytdl-server распознавание не прерывает.
- ✕ — отменить скачивание или удалить файл с сервера. Через `KEEP_DAYS` дней файлы удаляются сами
  (вместе с текстами; пока файл в очереди на распознавание, он не удаляется).
- Ссылка `http://192.168.x.x:9100/?url=<ссылка>` сразу добавляет скачивание — подходит для
  быстрой команды на iPhone («Поделиться» → команда открывает этот URL) или для закладки-букмарклета:
  ```
  javascript:location='http://192.168.x.x:9100/?url='+encodeURIComponent(location.href)
  ```

## Управление

```powershell
.\ytdl_service.ps1 status     # задача, процесс, версия yt-dlp, deno/ffmpeg, адреса
.\ytdl_service.ps1 restart    # после правки ytdl.env
.\ytdl_service.ps1 log        # лог в реальном времени
.\ytdl_service.ps1 update     # обновить yt-dlp вручную
.\ytdl_service.ps1 uninstall
```
yt-dlp обновляется при каждом старте сервера (`UPDATE_ON_START=1`) и кнопкой «Обновить yt-dlp» внизу страницы.
YouTube часто ломает скачивание — первым делом обновить.

## Настройки — `ytdl.env`

`PORT`, `DOWNLOAD_DIR` (`D:\Storage\Ytdl`), `FALLBACK_DIR` (`C:\Projects\ytdl-server\downloads`), `KEEP_DAYS`, `MAX_PARALLEL`, `MAX_ITEMS`, `UPDATE_ON_START`, `COOKIES_FILE`, `DENO_PATH`, `FFMPEG_PATH`,
`WHISPER_URL` (`http://127.0.0.1:9000`, пусто — кнопки «Распознать» нет), `WHISPER_API_KEY` (если в `whisper.env` задан `API_KEY`), `WHISPER_FORMATS` (по умолчанию `md,srt`).
Новая установка: `install` сам создаёт `ytdl.env` из `ytdl.env.example`.

## Если не скачивается

| Ошибка | Что делать |
|---|---|
| `Sign in to confirm you're not a bot` / `age-restricted` | положить cookies YouTube в `C:\Projects\ytdl-server\cookies.txt` (расширение «Get cookies.txt LOCALLY», формат Netscape), `restart` |
| X: `No video could be found` / `NSFW` / закрытый аккаунт | то же — cookies x.com в `cookies.txt` (один файл может содержать cookies обоих сайтов) |
| `No supported JavaScript runtime` / `n challenge solving failed` | проверить `deno` в `status`; `winget install DenoLand.Deno`, затем `install` заново |
| `ffmpeg not found` / `Postprocessing` | ffmpeg в PATH или `FFMPEG_PATH` в `ytdl.env` |
| Любая другая ошибка YouTube | `.\ytdl_service.ps1 update` |
| «Whisper-сервер недоступен» | Whisper не запущен: `C:\whisper-server\whisper_service.ps1 status`; адрес — `WHISPER_URL` |
| «Задача пропала из Whisper» | Whisper перезапускали, его очередь не сохраняется — нажать «Распознать» ещё раз |
| Страница не открывается с телефона | `status` → сервер работает? `firewall` от администратора; телефон в той же сети |
| `not digitally signed` | `Get-ChildItem *.ps1 \| Unblock-File` |

Cookies — это вход в твой аккаунт: держи файл только на этом ПК. Лучше брать cookies второстепенного аккаунта.

## Как устроено

`ytdl_server.py` — FastAPI + yt-dlp как библиотека. Очередь (`MAX_PARALLEL` потоков), прогресс через
progress hooks, каждое скачивание в своей папке `<хранилище>\<id>\` (путь в поле `dir` задачи) с `job.json` (список переживает перезапуск).
Эндпоинты: `GET /`, `POST /api/jobs {url, quality}`, `GET /api/jobs`, `GET /api/jobs/{id}/file/{n}`,
`POST /api/jobs/{id}/transcribe`, `GET /api/jobs/{id}/tr/{n}`, `DELETE /api/jobs/{id}`, `POST /api/update`, `GET /health`.

Распознавание: `POST /api/jobs/{id}/transcribe` вызывает у Whisper `POST /v1/local/transcribe {path, output_dir=папка задачи, overwrite}`
и сохраняет id задач Whisper в поле `tr` (в `job.json`). Фоновый поток раз в 3 с опрашивает `GET /v1/jobs/{id}`
(и `GET /v1/jobs` — место в очереди), по готовности записывает в `tr.files` пути к `.md`/`.srt`.
