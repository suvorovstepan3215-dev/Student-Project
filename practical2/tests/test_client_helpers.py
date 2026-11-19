from __future__ import annotations

import pytest

from mcp_client import (
    EXTERNAL_ALLOWED_TOOLS,
    EXTERNAL_CACHE_MAX_VALUE_CHARS,
    EXTERNAL_CACHE_TTL_SECONDS,
    MCPCallError,
    PacketTrace,
    _cache_key,
    call_tool_sync,
    clear_external_cache,
    get_cached_external,
    put_cached_external,
    sanitize_arguments,
)


def test_schema_sanitizer_coerces_types_but_never_invents_required_clinical_values():
    schema = {
        "type": "object",
        "properties": {
            "age": {"type": "integer", "minimum": 18, "maximum": 120},
            "query": {"type": "string"},
            "max_results": {"type": "integer", "default": 5, "minimum": 1, "maximum": 20},
        },
        "required": ["age", "query"],
    }
    args, defaults = sanitize_arguments(schema, {"age": "45", "query": "NEWS2"})
    assert args == {"age": 45, "query": "NEWS2", "max_results": 5}
    assert defaults == ["max_results"]
    with pytest.raises(ValueError, match="обязательное поле"):
        sanitize_arguments(schema, {"query": "NEWS2"})
    with pytest.raises(ValueError, match="меньше допустимого"):
        sanitize_arguments(schema, {"age": "17", "query": "NEWS2"})


def test_schema_sanitizer_enforces_exclusive_numeric_bounds():
    schema = {
        "type": "object",
        "properties": {"value": {"type": "number", "exclusiveMinimum": 0, "exclusiveMaximum": 10}},
        "required": ["value"],
    }
    assert sanitize_arguments(schema, {"value": "0.1"})[0] == {"value": 0.1}
    with pytest.raises(ValueError, match="должно быть больше"):
        sanitize_arguments(schema, {"value": 0})
    with pytest.raises(ValueError, match="должно быть меньше"):
        sanitize_arguments(schema, {"value": 10})


def test_schema_sanitizer_parses_array_and_bool_without_truthiness_guessing():
    schema = {
        "type": "object",
        "properties": {"terms": {"type": "array"}, "enabled": {"type": "boolean"}},
        "required": ["terms", "enabled"],
    }
    parsed, defaults = sanitize_arguments(schema, {"terms": "one, two", "enabled": "false"})
    assert parsed == {"terms": ["one", "two"], "enabled": False}
    assert defaults == []
    with pytest.raises(ValueError, match="не соответствует типу boolean"):
        sanitize_arguments(schema, {"terms": "x", "enabled": "yes"})


def test_packet_trace_captures_jsonrpc_shape_and_bounds_large_messages():
    class Message:
        def model_dump(self, **kwargs):
            return {"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "calculate_bmi"}}

    class Envelope:
        message = Message()

    trace = PacketTrace(max_message_chars=100)
    trace.record("client → server", Envelope())
    assert trace.as_list()[0]["message"]["method"] == "tools/call"

    class LargeMessage:
        def model_dump(self, **kwargs):
            return {"jsonrpc": "2.0", "result": "x" * 500}

    trace.record("server → client", LargeMessage())
    assert trace.as_list()[1]["message"]["truncated"] is True


def test_external_tool_allowlist_blocks_unrelated_remote_tools_before_network_access():
    with pytest.raises(MCPCallError, match="разрешённый список"):
        call_tool_sync("external", "pubmed_delete_article", {"pmid": "12345678"})


def test_external_public_result_cache_is_ttl_and_key_scoped(monkeypatch):
    clear_external_cache()
    clock = [100.0]
    monkeypatch.setattr("mcp_client.time.monotonic", lambda: clock[0])
    key = _cache_key("https://example.test/mcp", "pubmed_search_articles", {"query": "NEWS2"})
    assert put_cached_external(key, {"hits": [1]}) is True
    cached = get_cached_external(key)
    assert cached == {"hits": [1]}
    cached["hits"].append(2)
    assert get_cached_external(key) == {"hits": [1]}
    assert get_cached_external(key + "different") is None
    clock[0] += EXTERNAL_CACHE_TTL_SECONDS + 1
    assert get_cached_external(key) is None
    oversized_key = key + "-oversized"
    oversized = {"body": "x" * (EXTERNAL_CACHE_MAX_VALUE_CHARS + 1)}
    assert put_cached_external(oversized_key, oversized) is False
    assert get_cached_external(oversized_key) is None
    clear_external_cache()


def test_external_tool_allowlist_matches_all_documented_read_only_tools():
    assert EXTERNAL_ALLOWED_TOOLS == {
        "pubmed_search_articles",
        "pubmed_fetch_articles",
        "pubmed_fetch_fulltext",
        "pubmed_europepmc_search",
        "pubmed_europepmc_fetch",
        "pubmed_fetch_citation_metrics",
        "pubmed_format_citations",
        "pubmed_find_related",
        "pubmed_spell_check",
        "pubmed_lookup_mesh",
        "pubmed_lookup_citation",
        "pubmed_convert_ids",
    }


def test_schema_sanitizer_accepts_either_single_or_multiple_citation_formats():
    allowed = ["apa", "mla", "bibtex", "ris", "vancouver"]
    schema = {
        "type": "object",
        "properties": {
            "format": {
                "anyOf": [
                    {"type": "string", "enum": allowed},
                    {"type": "array", "items": {"type": "string", "enum": allowed}, "minItems": 1},
                ],
                "default": "apa",
            }
        },
        "required": ["format"],
    }
    assert sanitize_arguments(schema, {"format": ["apa", "vancouver"]})[0] == {
        "format": ["apa", "vancouver"]
    }
    assert sanitize_arguments(schema, {"format": "mla"})[0] == {"format": "mla"}
