"""Run the ClinicTools MCP server with ``python -m clinictools_mcp.server``."""

from __future__ import annotations

from mcp_server import main, server

__all__ = ["main", "server"]


if __name__ == "__main__":
    main()
