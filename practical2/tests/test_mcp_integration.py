from __future__ import annotations

import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from mcp_client import (
    MCPCallError,
    call_tool_sync,
    clear_external_cache,
    discover_tools_sync,
    get_cached_external,
)

ROOT = Path(__file__).resolve().parents[1]
PYTHON = sys.executable


def test_real_stdio_handshake_tool_listing_and_call_trace():
    state = discover_tools_sync("stdio", timeout_seconds=10)
    names = {tool["name"] for tool in state["tools"]}
    assert {"list_calculators", "calculate_bmi", "calculate_news2", "calculate_qsofa", "calculate_curb65", "calculate_wells_dvt", "calculate_has_bled"} <= names
    assert len(state["catalog"]["calculators"]) >= 5
    assert any(event["message"].get("method") == "tools/list" for event in state["trace"])

    result = call_tool_sync("stdio", "calculate_bmi", {"weight_kg": 70, "height_cm": 175, "age_years": 32})
    assert result["result"]["value"] == 22.9
    request = next(
        event["message"]
        for event in result["trace"]
        if event["direction"] == "client → server" and event["message"].get("method") == "tools/call"
    )
    assert request["jsonrpc"] == "2.0"
    assert request["params"]["name"] == "calculate_bmi"
    assert request["params"]["arguments"]["age_years"] == 32
    response = next(
        event["message"]
        for event in result["trace"]
        if event["direction"] == "server → client" and event["message"].get("id") == request["id"]
    )
    assert "result" in response


def test_stdio_tool_error_is_reported_with_request_and_response_trace():
    try:
        call_tool_sync("stdio", "calculate_bmi", {"weight_kg": 70, "height_cm": 175, "age_years": 17})
    except MCPCallError as exc:
        assert any(
            event["message"].get("method") == "tools/call"
            for event in exc.trace
            if event["direction"] == "client → server"
        )
        assert any(
            event["direction"] == "server → client" and "result" in event["message"]
            for event in exc.trace
        )
        return
    raise AssertionError("out-of-range age should be returned as an MCP tool error")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_for_port(port: int, process: subprocess.Popen, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("SSE MCP server exited before opening its port")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.1)
    raise TimeoutError("SSE MCP server did not open its port")


def _start_server(script: Path | str, arguments: list[str], env: dict[str, str] | None = None) -> subprocess.Popen:
    child_env = None
    if env is not None:
        import os

        child_env = {**os.environ, **env}
    command = [PYTHON, str(script), *arguments] if isinstance(script, Path) else [PYTHON, "-m", script, *arguments]
    return subprocess.Popen(
        command,
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=child_env,
    )


def test_real_sse_handshake_and_tool_call():
    port = _free_port()
    process = _start_server(
        "clinictools_mcp.server",
        ["--transport", "sse", "--host", "127.0.0.1", "--port", str(port)],
    )
    try:
        _wait_for_port(port, process)
        url = f"http://127.0.0.1:{port}/sse"
        state = discover_tools_sync("sse", timeout_seconds=8, sse_url=url, retries=1)
        assert any(tool["name"] == "calculate_news2" for tool in state["tools"])
        result = call_tool_sync(
            "sse",
            "calculate_qsofa",
            {
                "age_years": 50,
                "respiratory_rate": 22,
                "systolic_bp_mm_hg": 100,
                "altered_mentation": False,
            },
            timeout_seconds=8,
            sse_url=url,
            retries=1,
        )
        assert result["result"]["value"] == 2
        assert any(event["message"].get("method") == "tools/call" for event in result["trace"])
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def test_external_streamable_http_mcp_tool_allowlist_and_trace(monkeypatch):
    port = _free_port()
    process = _start_server(ROOT / "tests" / "fake_pubmed_server.py", ["--port", str(port)])
    try:
        _wait_for_port(port, process)
        url = f"http://127.0.0.1:{port}/mcp"
        clear_external_cache()
        state = discover_tools_sync("external", timeout_seconds=8, external_url=url)
        names = {tool["name"] for tool in state["tools"]}
        assert {
            "pubmed_search_articles",
            "pubmed_fetch_articles",
            "pubmed_fetch_fulltext",
            "pubmed_europepmc_search",
            "pubmed_europepmc_fetch",
            "pubmed_lookup_mesh",
            "pubmed_spell_check",
            "pubmed_lookup_citation",
            "pubmed_convert_ids",
            "pubmed_fetch_citation_metrics",
            "pubmed_format_citations",
            "pubmed_find_related",
        } <= names

        result = call_tool_sync(
            "external",
            "pubmed_search_articles",
            {"query": "qSOFA validation", "maxResults": 3},
            timeout_seconds=8,
            external_url=url,
        )
        assert result["result"]["summaries"][0]["pmid"] == "37806223"
        assert any(event["message"].get("method") == "tools/call" for event in result["trace"])

        cached = call_tool_sync(
            "external",
            "pubmed_search_articles",
            {"query": "qSOFA validation", "maxResults": 3},
            timeout_seconds=8,
            external_url=url,
        )
        assert cached["cache_hit"] is True
        assert cached["trace"] == []
        assert get_cached_external("missing") is None

        details = call_tool_sync(
            "external",
            "pubmed_fetch_articles",
            {"pmids": ["123"]},
            timeout_seconds=8,
            external_url=url,
        )
        assert details["result"]["articles"][0]["abstractText"]
        assert details["cache_stored"] is True
        full_text = call_tool_sync(
            "external",
            "pubmed_fetch_fulltext",
            {"pmids": ["123"]},
            timeout_seconds=8,
            external_url=url,
        )
        assert "Synthetic full text" in full_text["result"]["fullText"]
        assert full_text["cache_stored"] is False

        formatted = call_tool_sync(
            "external",
            "pubmed_format_citations",
            {"pmids": ["123"], "format": ["apa", "vancouver"]},
            timeout_seconds=8,
            external_url=url,
        )
        assert "vancouver" in formatted["result"]["citations"][0]["citations"]
        related = call_tool_sync(
            "external",
            "pubmed_find_related",
            {"pmid": "123", "relationship": "cited_by", "maxResults": 5},
            timeout_seconds=8,
            external_url=url,
        )
        assert related["result"]["articles"][0]["pmid"] == "456"

        monkeypatch.setattr("mcp_client.EXTERNAL_MAX_RESULT_CHARS", 1)
        with pytest.raises(MCPCallError, match="Ответ PubMed") as error:
            call_tool_sync("external", "pubmed_lookup_mesh", {"term": "NEWS2"}, external_url=url)
        assert any(event["message"].get("method") == "tools/call" for event in error.value.trace)
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
