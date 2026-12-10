"""WhisperClient (transcribe/whisper_client.py) error mapping and request shape, with a fake opener."""
import io
import json
import urllib.error

import pytest

from transcribe.whisper_client import WhisperClient, WhisperError


class FakeResponse:
    def __init__(self, body: bytes):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeOpener:
    """Records the request and returns a response or raises the given exception."""

    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.requests = []
        self.timeouts = []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        self.timeouts.append(timeout)
        if self.error is not None:
            raise self.error
        return FakeResponse(self.result)


def _http_error(code, body: bytes | None, reason="Reason"):
    fp = io.BytesIO(body) if body is not None else None
    return urllib.error.HTTPError("http://w/v1", code, reason, {}, fp)


def _client(opener, url="http://127.0.0.1:9000", key=""):
    return WhisperClient(url, key, opener=opener)


# ---- success path and request shape
def test_submit_returns_ids_and_sends_path_with_spaces_and_cyrillic():
    op = FakeOpener(result=json.dumps({"jobs": [{"id": "w1"}, {"id": "w2"}]}).encode())
    ids = _client(op).submit(r"D:\Storage\Ytdl\j1\Лекция 1 [ab].mp4", r"D:\Storage\Ytdl\j1", "md,srt")
    assert ids == ["w1", "w2"]
    req = op.requests[0]
    assert req.get_method() == "POST"
    assert req.full_url == "http://127.0.0.1:9000/v1/local/transcribe"
    body = json.loads(req.data.decode("utf-8"))
    assert body == {"path": r"D:\Storage\Ytdl\j1\Лекция 1 [ab].mp4", "output_dir": r"D:\Storage\Ytdl\j1",
                    "overwrite": True, "formats": "md,srt"}


def test_submit_omits_formats_when_empty():
    op = FakeOpener(result=b'{"jobs": []}')
    assert _client(op).submit("p", "o", "") == []
    assert "formats" not in json.loads(op.requests[0].data.decode("utf-8"))


def test_submit_without_jobs_key_returns_empty_list():
    op = FakeOpener(result=b"{}")
    assert _client(op).submit("p", "o") == []


def test_trailing_slash_in_url_is_stripped_once():
    op = FakeOpener(result=b"{}")
    _client(op, url="http://h:9000//").list_jobs()
    assert op.requests[0].full_url == "http://h:9000/v1/jobs"


def test_api_key_adds_bearer_header_only_when_set():
    op = FakeOpener(result=b"{}")
    _client(op, key="secret").list_jobs()
    assert op.requests[0].get_header("Authorization") == "Bearer secret"
    op2 = FakeOpener(result=b"{}")
    _client(op2, key="").list_jobs()
    assert op2.requests[0].has_header("Authorization") is False


def test_get_job_is_get_without_body_and_sends_json_content_type():
    op = FakeOpener(result=json.dumps({"status": "running", "progress": 40}, ensure_ascii=False).encode())
    st = _client(op).get_job("w9")
    assert st == {"status": "running", "progress": 40}
    req = op.requests[0]
    assert req.get_method() == "GET" and req.data is None
    assert req.get_header("Content-type") == "application/json"
    assert req.full_url.endswith("/v1/jobs/w9")


def test_utf8_response_body_with_cyrillic_error_text_is_decoded():
    op = FakeOpener(result='{"status":"error","error":"Файл не найден ✨"}'.encode("utf-8"))
    assert _client(op).get_job("x")["error"] == "Файл не найден ✨"


def test_default_timeout_is_passed_to_opener():
    op = FakeOpener(result=b"{}")
    _client(op).list_jobs()
    assert op.timeouts == [15]


# ---- error mapping
def test_http_error_with_json_detail_maps_to_status_and_message():
    op = FakeOpener(error=_http_error(404, b'{"detail": "job not found"}'))
    with pytest.raises(WhisperError) as ei:
        _client(op).get_job("gone")
    assert ei.value.status == 404
    assert str(ei.value) == "Whisper 404: job not found"


def test_http_error_with_non_json_body_uses_reason():
    op = FakeOpener(error=_http_error(500, b"<html>boom</html>", reason="Internal Server Error"))
    with pytest.raises(WhisperError) as ei:
        _client(op).submit("p", "o")
    assert ei.value.status == 500
    assert str(ei.value) == "Whisper 500: Internal Server Error"


def test_http_error_without_body_uses_reason():
    op = FakeOpener(error=_http_error(503, None, reason="Busy"))
    with pytest.raises(WhisperError) as ei:
        _client(op).list_jobs()
    assert ei.value.status == 503 and str(ei.value) == "Whisper 503: Busy"


def test_http_error_with_json_list_body_falls_back_to_reason():
    # FastAPI validation errors are a list, not an object: .get() fails and the reason is used.
    op = FakeOpener(error=_http_error(422, b'[{"loc": ["body"], "msg": "bad"}]', reason="Unprocessable"))
    with pytest.raises(WhisperError) as ei:
        _client(op).submit("p", "o")
    assert str(ei.value) == "Whisper 422: Unprocessable"


@pytest.mark.parametrize("err", [urllib.error.URLError("refused"), ConnectionResetError("reset"),
                                 TimeoutError("timed out")])
def test_network_failures_have_no_status_and_name_the_url(err):
    op = FakeOpener(error=err)
    with pytest.raises(WhisperError) as ei:
        _client(op).list_jobs()
    assert ei.value.status is None
    assert "Whisper-сервер недоступен (http://127.0.0.1:9000)" in str(ei.value)


def test_whisper_error_is_not_raised_from_inside_the_original_exception_context():
    op = FakeOpener(error=urllib.error.URLError("refused"))
    with pytest.raises(WhisperError) as ei:
        _client(op).list_jobs()
    assert ei.value.__cause__ is None and ei.value.__suppress_context__ is True


def test_non_json_success_body_is_reported_as_whisper_error():
    op = FakeOpener(result=b"")
    with pytest.raises(WhisperError):
        _client(op).list_jobs()
