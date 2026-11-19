from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_cursor_config_generator_writes_a_working_python_module_command(tmp_path):
    config_path = tmp_path / ".cursor" / "mcp.json"
    created = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "mcp_config.py"), "--output", str(config_path)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert created.returncode == 0, created.stderr

    config = json.loads(config_path.read_text(encoding="utf-8"))
    server = config["mcpServers"]["clinictools"]
    assert server["args"] == ["-m", "clinictools_mcp.server"]
    assert server["env"]["PYTHONPATH"] == str(ROOT)

    help_result = subprocess.run(
        [server["command"], *server["args"], "--help"],
        cwd=tmp_path,
        env={**os.environ, **server["env"]},
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert help_result.returncode == 0, help_result.stderr
    assert "--transport" in help_result.stdout
