from __future__ import annotations

import socket
from types import SimpleNamespace

import pytest

from start_demo import _wait_for_tcp_port


class _RunningProcess:
    def poll(self) -> None:
        return None


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_start_demo_waits_until_local_mcp_port_is_open():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        _wait_for_tcp_port(port, _RunningProcess(), timeout=0.2)


def test_start_demo_reports_early_server_exit_and_timeout():
    stopped = SimpleNamespace(poll=lambda: 1)
    with pytest.raises(RuntimeError, match="завершился"):
        _wait_for_tcp_port(_free_port(), stopped, timeout=0.1)

    with pytest.raises(TimeoutError, match="не открыл порт"):
        _wait_for_tcp_port(_free_port(), _RunningProcess(), timeout=0.02)
