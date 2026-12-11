"""Wait until a TCP port can be bound (the previous server process may still hold it after a restart).

Layer: adapter (sockets). Exports: wait_port_free().
wait_port_free(host, port, timeout=30) tries to bind once a second and returns when it succeeds
or the timeout passes (uvicorn then reports the busy port itself).
"""

import socket
import time


def wait_port_free(host: str, port: int, timeout: float = 30) -> None:
    end = time.time() + timeout
    while time.time() < end:
        with socket.socket() as s:
            try:
                s.bind((host, port))
                return
            except OSError:
                time.sleep(1)
