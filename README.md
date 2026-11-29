# ytdl-server — скачивание видео с YouTube и X через веб-страницу в локальной сети

Открываешь `http://192.168.x.x:9100/` с любого устройства дома, вставляешь ссылку, получаешь файл.
Внутри yt-dlp: кроме YouTube и X работают Instagram, TikTok, Vimeo, Reddit и ещё ~1800 сайтов.

## Установка (один раз)

Нужно: Python и ffmpeg в PATH (уже стоят для Whisper). Deno скрипт поставит сам через winget.

1. Распаковать в `C:\ytdl-server\`.
2. PowerShell **от администратора**:
   ```powershell
   cd C:\ytdl-server
   Get-ChildItem *.ps1 | Unblock-File
   .\ytdl_service.ps1 install
   ```
   Скрипт ставит `yt-dlp[default]`, `fastapi`, `uvicorn`, Deno, прописывает пути в `ytdl.env`,
   создаёт задачу Планировщика `YtdlServer` (старт вместе с Windows без входа в систему),
   открывает TCP 9100 для локальной сети и Tailscale и запускает сервер.
3. Открыть адрес из вывода, например `http://192.168.x.x:9100/`.

## Работа

- Вставить ссылку: если в поле вставлена ссылка, скачивание начинается сразу; можно выбрать качество и нажать «Скачать».
- Качество (выбор запоминается в браузере):
  | Пункт | Что получится |
  |---|---|
  | MP4 до 1080p | H.264 + AAC, открывается везде (телефон, ТВ, Telegram) — по умолчанию |
  | MP4 до 720p | то же, меньше размер |
  | Максимум | до 4K, VP9/AV1, контейнер MKV |
  | MP3 / M4A | только звук |
- Кнопка «⬇ MP4 · 120 МБ» отдаёт файл в браузер. Файлы также лежат на ПК в `D:\Storage\Ytdl\<id>\`.
  Если диска D нет — в `C:\ytdl-server\downloads\`; проверка идёт при каждом новом скачивании,
  так что после возвращения диска сервер сам снова пишет на D. Файлы на отключённом диске
  не отдаются (ошибка «Папка недоступна»), не удаляются автоочисткой и снова видны после `restart`.
- ✕ — отменить скачивание или удалить файл с сервера. Через `KEEP_DAYS` дней файлы удаляются сами.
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

`PORT`, `DOWNLOAD_DIR` (`D:\Storage\Ytdl`), `FALLBACK_DIR` (`C:\ytdl-server\downloads`), `KEEP_DAYS`, `MAX_PARALLEL`, `MAX_ITEMS`, `UPDATE_ON_START`, `COOKIES_FILE`, `DENO_PATH`, `FFMPEG_PATH`.

## Если не скачивается

| Ошибка | Что делать |
|---|---|
| `Sign in to confirm you're not a bot` / `age-restricted` | положить cookies YouTube в `C:\ytdl-server\cookies.txt` (расширение «Get cookies.txt LOCALLY», формат Netscape), `restart` |
| X: `No video could be found` / `NSFW` / закрытый аккаунт | то же — cookies x.com в `cookies.txt` (один файл может содержать cookies обоих сайтов) |
| `No supported JavaScript runtime` / `n challenge solving failed` | проверить `deno` в `status`; `winget install DenoLand.Deno`, затем `install` заново |
| `ffmpeg not found` / `Postprocessing` | ffmpeg в PATH или `FFMPEG_PATH` в `ytdl.env` |
| Любая другая ошибка YouTube | `.\ytdl_service.ps1 update` |
| Страница не открывается с телефона | `status` → сервер работает? `firewall` от администратора; телефон в той же сети |
| `not digitally signed` | `Get-ChildItem *.ps1 \| Unblock-File` |

Cookies — это вход в твой аккаунт: держи файл только на этом ПК. Лучше брать cookies второстепенного аккаунта.

## Как устроено

`ytdl_server.py` — FastAPI + yt-dlp как библиотека. Очередь (`MAX_PARALLEL` потоков), прогресс через
progress hooks, каждое скачивание в своей папке `<хранилище>\<id>\` (путь в поле `dir` задачи) с `job.json` (список переживает перезапуск).
Эндпоинты: `GET /`, `POST /api/jobs {url, quality}`, `GET /api/jobs`, `GET /api/jobs/{id}/file/{n}`,
`DELETE /api/jobs/{id}`, `POST /api/update`, `GET /health`.
