"""Port wait (runtime/port_wait.py): returns at once for a free port, gives up after the timeout for a busy one."""

import socket

from runtime import port_wait


class _Clock:
    """Fake time: sleep() moves the clock, so the busy-port case needs no real waiting."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = 0

    def time(self):
        return self.now

    def sleep(self, s):
        self.sleeps += 1
        self.now += s


def test_wait_port_free_returns_at_once_for_free_port_and_times_out_for_busy(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(port_wait, "time", clock)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    port_wait.wait_port_free("127.0.0.1", port, timeout=5)
    assert clock.sleeps == 0
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port_wait.wait_port_free("127.0.0.1", busy.getsockname()[1], timeout=3)
    assert clock.sleeps == 3  # one bind attempt per second until the timeout
