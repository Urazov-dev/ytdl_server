"""HTTP client for the Whisper server on the same PC (JSON over urllib).

Layer: adapter (Whisper HTTP API). Exports: WhisperClient (errors: transcribe/whisper_error.py).
WhisperClient(url, api_key): submit(path, output_dir, formats) -> [Whisper job ids],
get_job(wid) -> job state, list_jobs() -> the Whisper queue.
Every failure becomes WhisperError; .status is the HTTP code (404 = the Whisper job is gone),
None when the server is unreachable. Messages are shown on the page.
Easy to break: Whisper reads the file from disk by path, so both servers must see the same folders.
"""
import json
import urllib.error
import urllib.request

from transcribe.whisper_error import WhisperError  # noqa: F401 (re-exported)


class WhisperClient:
    def __init__(self, url: str, api_key: str = "", opener=None, timeout: float = 15):
        self.url = url.rstrip("/")
        self.api_key = api_key
        self.opener = opener or urllib.request.urlopen
        self.timeout = timeout

    def _call(self, method: str, path: str, body=None):
        req = urllib.request.Request(self.url + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        if self.api_key:
            req.add_header("Authorization", f"Bearer {self.api_key}")
        try:
            with self.opener(req, timeout=self.timeout) as r:
                raw = r.read()
            try:
                return json.loads(raw.decode("utf-8"))
            except ValueError:  # JSONDecodeError and UnicodeDecodeError are ValueErrors
                raise WhisperError(f"Whisper: неверный ответ ({len(raw)} байт)") from None
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read().decode("utf-8")).get("detail")
            except Exception:  # noqa: BLE001
                detail = None
            raise WhisperError(f"Whisper {e.code}: {detail or e.reason}", e.code) from None
        except (urllib.error.URLError, OSError) as e:
            raise WhisperError(f"Whisper-сервер недоступен ({self.url}): {getattr(e, 'reason', e)}") from None

    def submit(self, path: str, output_dir: str, formats: str = "") -> list:
        body = {"path": path, "output_dir": output_dir, "overwrite": True}
        if formats:
            body["formats"] = formats
        res = self._call("POST", "/v1/local/transcribe", body)
        return [j["id"] for j in res.get("jobs", [])]

    def get_job(self, wid: str) -> dict:
        return self._call("GET", f"/v1/jobs/{wid}")

    def list_jobs(self) -> list:
        return self._call("GET", "/v1/jobs")
