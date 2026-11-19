"""Start the local SSE MCP service and Streamlit host with one command."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _wait_for_tcp_port(port: int, process: subprocess.Popen, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        exit_code = process.poll()
        if exit_code is not None:
            raise RuntimeError(f"Локальный SSE MCP завершился с кодом {exit_code}.")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                if process.poll() is None:
                    return
        except OSError:
            time.sleep(0.1)
    raise TimeoutError(f"Локальный SSE MCP не открыл порт {port} за {timeout:g} с.")


def main() -> int:
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "clinictools_mcp.server",
            "--transport",
            "sse",
            "--host",
            "127.0.0.1",
            "--port",
            "8000",
        ],
        cwd=ROOT,
        env=os.environ.copy(),
    )
    ui_command = [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        str(ROOT / "streamlit_app.py"),
        "--server.address=0.0.0.0",
        "--server.port=8501",
        "--browser.gatherUsageStats=false",
    ]
    try:
        _wait_for_tcp_port(8000, server)
        return subprocess.call(ui_command, cwd=ROOT, env=os.environ.copy())
    except KeyboardInterrupt:
        return 130
    except (RuntimeError, TimeoutError) as exc:
        print(f"Не удалось запустить локальный MCP: {exc}", file=sys.stderr)
        return 1
    finally:
        if server.poll() is None:
            server.send_signal(signal.SIGTERM)
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)


if __name__ == "__main__":
    raise SystemExit(main())
