"""The error every Whisper server failure becomes.

Layer: domain (plain exception class). Exports: WhisperError.
.status is the HTTP code (404 = the Whisper job is gone after a Whisper restart),
None when the server is unreachable or its answer is unreadable. The message is shown on the page.
Kept apart from the HTTP client so the transcription service does not import the adapter.
"""


class WhisperError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status
