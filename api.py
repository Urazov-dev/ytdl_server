"""HTTP API and the page route: parse the request, call one service function, return its result.

Layer: transport (FastAPI). Exports: create_app(), NewJob.
create_app(jobs, transcribe, updater, page, health) builds the FastAPI app; page() and health()
are zero-argument callables wired by the entry point. errors.ServiceError from any service
becomes {"detail": message} with the error's HTTP status (same shape as HTTPException).
Endpoints: GET /, POST/GET /api/jobs, GET /api/jobs/{id}/file/{n}, POST /api/jobs/{id}/transcribe,
GET /api/jobs/{id}/tr/{n}, DELETE /api/jobs/{id}, POST /api/update, GET /health.
"""

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel

from download.presets import DEFAULT_QUALITY
from errors import ServiceError
from jobs.state import public


class NewJob(BaseModel):
    url: str
    quality: str = DEFAULT_QUALITY


def create_app(jobs, transcribe, updater, page, health) -> FastAPI:
    app = FastAPI(title="ytdl-server")

    @app.exception_handler(ServiceError)
    def service_error(_request: Request, e: ServiceError):
        return JSONResponse(status_code=e.status, content={"detail": e.message})

    @app.get("/", response_class=HTMLResponse)
    def index():
        return page()

    @app.post("/api/jobs")
    def create_job(req: NewJob):
        return jobs.create(req.url, req.quality)

    @app.get("/api/jobs")
    def list_jobs():
        return jobs.list_public()

    @app.get("/api/jobs/{jid}/file/{n}")
    def get_file(jid: str, n: int):
        path, name = jobs.file_path(jid, n)
        return FileResponse(path, filename=name, media_type="application/octet-stream")

    @app.post("/api/jobs/{jid}/transcribe")
    def transcribe_job(jid: str):
        """Send the downloaded file(s) to the Whisper server; transcripts land in the same folder."""
        return public(transcribe.start(jid))

    @app.get("/api/jobs/{jid}/tr/{n}")
    def get_transcript(jid: str, n: int):
        path, name = jobs.transcript_path(jid, n)
        return FileResponse(path, filename=name, media_type="text/plain; charset=utf-8")

    @app.delete("/api/jobs/{jid}")
    def delete_job(jid: str):
        return jobs.delete(jid)

    @app.post("/api/update")
    def update_ytdlp():
        """Update yt-dlp and restart the server process (if nothing is downloading)."""
        return updater.update()

    @app.get("/health")
    def health_route():
        return health()

    return app
