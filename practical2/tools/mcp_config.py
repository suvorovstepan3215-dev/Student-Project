"""Print or write an IDE-ready stdio MCP configuration for this checkout."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def build_config() -> dict[str, object]:
    return {
        "mcpServers": {
            "clinictools": {
                "command": sys.executable,
                "args": ["-m", "clinictools_mcp.server"],
                "env": {
                    "PYTHONUTF8": "1",
                    "PYTHONIOENCODING": "utf-8",
                    "PYTHONPATH": str(ROOT),
                },
            }
        }
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Print ClinicTools MCP stdio configuration")
    parser.add_argument("--output", type=Path, help="Optional path to write JSON; omitted means stdout only")
    args = parser.parse_args()
    rendered = json.dumps(build_config(), ensure_ascii=False, indent=2) + "\n"
    if args.output is None:
        sys.stdout.write(rendered)
        return 0
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(rendered, encoding="utf-8")
    print(f"Wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
