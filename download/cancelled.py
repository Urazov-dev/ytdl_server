"""The signal that a download was cancelled by the user.

Layer: domain (plain exception class). Exports: Cancelled.
The yt-dlp adapter raises it from its hooks when events.should_cancel() is true;
download/service.py catches it to mark the job "cancelled" and remove its folder.
Kept apart from the adapter so the service does not import yt_dlp.
"""


class Cancelled(Exception):
    pass
