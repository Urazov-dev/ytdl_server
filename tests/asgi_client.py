"""Tiny in-process HTTP client for a Starlette/FastAPI app (httpx is not installed).

request(app, method, target, json=..., content=...) drives the ASGI app directly and returns
Response(status, headers, body). Lifespan is not run. The path is percent-decoded like a real
server does before routing, so "%2F" inside a path segment becomes "/".
"""
import asyncio
import json as _json
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit


@dataclass
class Response:
    status: int
    headers: dict
    body: bytes

    def json(self):
        return _json.loads(self.body.decode("utf-8"))

    @property
    def text(self) -> str:
        return self.body.decode("utf-8")


def request(app, method: str, target: str, json=None, content: bytes | None = None,
            headers: dict | None = None) -> Response:
    parts = urlsplit(target)
    hdrs = {}
    if json is not None:
        body = _json.dumps(json, ensure_ascii=False).encode("utf-8")
        hdrs["content-type"] = "application/json"
    else:
        body = content or b""
    hdrs.update({k.lower(): v for k, v in (headers or {}).items()})
    hdrs["content-length"] = str(len(body))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "server": ("testserver", 80),
        "client": ("127.0.0.1", 50000),
        "root_path": "",
        "path": unquote(parts.path),
        "raw_path": parts.path.encode("utf-8"),
        "query_string": parts.query.encode("utf-8"),
        "headers": [(b"host", b"testserver")] + [(k.encode("latin-1"), v.encode("latin-1"))
                                                 for k, v in hdrs.items()],
    }

    async def _run():
        sent = False

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            # Block like a live connection: answering "disconnect" here would cancel streaming
            # responses (FileResponse) before their body is sent. The app's task group cancels us.
            await asyncio.Event().wait()
            return {"type": "http.disconnect"}

        messages = []

        async def send(message):
            messages.append(message)

        await app(scope, receive, send)
        return messages

    messages = asyncio.run(_run())
    status = 500
    out_headers = {}
    chunks = []
    for m in messages:
        if m["type"] == "http.response.start":
            status = m["status"]
            out_headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in m.get("headers", [])}
        elif m["type"] == "http.response.body":
            chunks.append(m.get("body", b""))
    return Response(status, out_headers, b"".join(chunks))
