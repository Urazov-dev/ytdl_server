"""Service errors shared by every feature; the API maps each class to one HTTP status.

Layer: domain (plain exception classes, no I/O, no web framework).
Exports: ServiceError and its subclasses InvalidInput (400), NotFound (404), Conflict (409),
Failed (500), UpstreamError (502), Unavailable (503).
Services raise these with a user-facing message (Russian, shown on the page as is);
api.py turns them into {"detail": message} responses.
"""


class ServiceError(Exception):
    status = 500

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class InvalidInput(ServiceError):
    status = 400


class NotFound(ServiceError):
    status = 404


class Conflict(ServiceError):
    status = 409


class Failed(ServiceError):
    status = 500


class UpstreamError(ServiceError):
    status = 502


class Unavailable(ServiceError):
    status = 503
