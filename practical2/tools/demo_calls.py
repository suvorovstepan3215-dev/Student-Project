"""Run one synthetic example through each MCP transport."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mcp_client import call_tool_sync, discover_tools_sync, sanitize_arguments  # noqa: E402


def _print_call(label: str, source: str, tool: str, arguments: dict[str, Any], **options: Any) -> None:
    print(f"\n=== {label}: {tool} ===")
    try:
        response = call_tool_sync(source, tool, arguments, timeout_seconds=20, **options)
    except Exception as exc:  # Keep remaining transports demonstrable if one is unavailable.
        print(f"ERROR: {type(exc).__name__}: {exc}")
        return
    print(json.dumps(response.get("result"), ensure_ascii=False, indent=2))
    print(f"JSON-RPC packets captured: {len(response.get('trace', []))}")
    if response.get("cache_hit"):
        print("This result came from the in-memory public-evidence cache.")


def _generic_pubmed_arguments(discovery: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    tool_name = "pubmed_search_articles"
    tool = next((item for item in discovery["tools"] if item.get("name") == tool_name), None)
    if tool is None:
        raise RuntimeError(f"PubMed MCP does not expose the expected {tool_name} tool")
    schema = tool.get("inputSchema") or tool.get("input_schema") or {}
    properties = schema.get("properties") or {}
    query_field = next(
        (name for name in properties if "query" in name.lower() and properties[name].get("type") == "string"),
        None,
    )
    if query_field is None:
        raise RuntimeError("Could not identify a string query field in the PubMed MCP JSON Schema")
    arguments, _defaults = sanitize_arguments(schema, {query_field: "NEWS2 validation"})
    return tool_name, arguments


def main() -> int:
    print("All inputs below are synthetic/general educational examples; no patient data is sent.")

    _print_call(
        "Local stdio",
        "stdio",
        "calculate_bmi",
        {"weight_kg": 70, "height_cm": 175, "age_years": 32},
    )

    _print_call(
        "Local network SSE",
        "sse",
        "calculate_qsofa",
        {
            "age_years": 50,
            "respiratory_rate": 22,
            "systolic_bp_mm_hg": 100,
            "altered_mentation": False,
        },
    )

    print("\n=== External PubMed Streamable HTTP ===")
    try:
        discovery = discover_tools_sync("external", timeout_seconds=20)
        tool_name, arguments = _generic_pubmed_arguments(discovery)
        _print_call(
            "External PubMed",
            "external",
            tool_name,
            arguments,
        )
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}")

    print("\nInspect packet captures in the Streamlit interface for a complete request/response transcript.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
