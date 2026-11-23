"""Protocol-level clients and tracing for the three MCP transports.

The Streamlit UI talks to tools through this module only; it does not import or
call clinical calculation functions directly.
"""

from __future__ import annotations

import asyncio
import copy
import json
import math
import os
import sys
import threading
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from mcp import ClientSession, StdioServerParameters
from mcp.client.sse import sse_client
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

PROJECT_DIR = Path(__file__).resolve().parent
SOURCE_IDS = ("stdio", "sse", "external")
DEFAULT_EXTERNAL_MCP_URL = "https://pubmed.caseyjhand.com/mcp"
DEFAULT_SSE_URL = "http://127.0.0.1:8000/sse"
EXTERNAL_ALLOWED_TOOLS = frozenset(
    {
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
    }
)
EXTERNAL_CACHEABLE_TOOLS = EXTERNAL_ALLOWED_TOOLS - {"pubmed_fetch_fulltext"}
EXTERNAL_CACHE_TTL_SECONDS = 300
EXTERNAL_CACHE_MAX_ENTRIES = 128
EXTERNAL_CACHE_MAX_VALUE_CHARS = 250_000
EXTERNAL_MAX_RESULT_CHARS = 2_000_000
_EXTERNAL_CACHE: OrderedDict[str, tuple[float, Any]] = OrderedDict()
_EXTERNAL_CACHE_LOCK = threading.RLock()
_DYNAMIC_EXTERNAL_TOOLS: set[str] = set()
_DYNAMIC_EXTERNAL_TOOLS_LOCK = threading.RLock()


class MCPCallError(RuntimeError):
    """A transport, protocol, timeout, or MCP tool-call error for the UI."""

    def __init__(self, message: str, trace: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.trace = trace or []


class PacketTrace:
    """Small in-memory capture of actual JSON-RPC messages at the SDK stream boundary."""

    def __init__(self, max_events: int = 200, max_message_chars: int = 24000) -> None:
        self.events: list[dict[str, Any]] = []
        self.max_events = max_events
        self.max_message_chars = max_message_chars
        self.truncated = False

    def record(self, direction: str, item: Any) -> None:
        message = getattr(item, "message", item)
        if isinstance(message, BaseException):
            return
        if hasattr(message, "model_dump"):
            payload = message.model_dump(by_alias=True, mode="json", exclude_none=True)
        elif isinstance(message, dict):
            payload = message
        else:
            return
        encoded = json.dumps(payload, ensure_ascii=False, default=str)
        event: dict[str, Any] = {"direction": direction, "message": payload}
        if len(encoded) > self.max_message_chars:
            event["message"] = {
                "truncated": True,
                "preview": encoded[: self.max_message_chars],
                "original_characters": len(encoded),
            }
            self.truncated = True
        if len(self.events) >= self.max_events:
            self.events.pop(0)
            self.truncated = True
        self.events.append(event)

    def as_list(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self.events)


class _TracingReceiveStream:
    def __init__(self, inner: Any, trace: PacketTrace) -> None:
        self._inner = inner
        self._trace = trace
        self.last_context = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def __aiter__(self) -> _TracingReceiveStream:
        return self

    async def __anext__(self) -> Any:
        try:
            item = await self._inner.__anext__()
        except StopAsyncIteration:
            raise
        self.last_context = getattr(self._inner, "last_context", None)
        self._trace.record("server → client", item)
        return item

    async def receive(self) -> Any:
        item = await self._inner.receive()
        self.last_context = getattr(self._inner, "last_context", None)
        self._trace.record("server → client", item)
        return item

    async def __aenter__(self) -> _TracingReceiveStream:
        await self._inner.__aenter__()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> Any:
        return await self._inner.__aexit__(exc_type, exc, tb)


class _TracingSendStream:
    def __init__(self, inner: Any, trace: PacketTrace) -> None:
        self._inner = inner
        self._trace = trace

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def send(self, item: Any) -> None:
        self._trace.record("client → server", item)
        await self._inner.send(item)

    async def __aenter__(self) -> _TracingSendStream:
        await self._inner.__aenter__()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> Any:
        return await self._inner.__aexit__(exc_type, exc, tb)


@asynccontextmanager
async def _transport_streams(
    source: Literal["stdio", "sse", "external"],
    *,
    timeout_seconds: float,
    external_url: str | None = None,
    sse_url: str | None = None,
):
    if source == "stdio":
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "clinictools_mcp.server"],
            cwd=str(PROJECT_DIR),
            env={"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
        )
        async with stdio_client(params) as streams:
            yield streams
        return
    if source == "sse":
        url = sse_url or os.environ.get("LOCAL_SSE_MCP_URL", DEFAULT_SSE_URL)
        async with sse_client(url, timeout=min(timeout_seconds, 5.0), sse_read_timeout=timeout_seconds) as streams:
            yield streams
        return
    if source == "external":
        url = external_url or os.environ.get("PUBMED_MCP_URL", DEFAULT_EXTERNAL_MCP_URL)
        async with streamable_http_client(url) as streams:
            yield streams
        return
    raise ValueError(f"Неизвестный MCP-источник: {source}")


def _tool_to_dict(tool: Any) -> dict[str, Any]:
    if hasattr(tool, "model_dump"):
        data = tool.model_dump(by_alias=True, mode="json", exclude_none=True)
    elif isinstance(tool, dict):
        data = dict(tool)
    else:
        data = {key: getattr(tool, key) for key in ("name", "title", "description", "annotations") if hasattr(tool, key)}
        schema = getattr(tool, "inputSchema", None) or getattr(tool, "input_schema", None)
        if schema is not None:
            data["inputSchema"] = schema
    if "inputSchema" not in data and "input_schema" in data:
        data["inputSchema"] = data.pop("input_schema")
    return data


def payload_from_result(result: Any) -> Any:
    """Extract structured content when present, otherwise parse textual tool output."""
    if getattr(result, "is_error", False):
        messages = [
            block.text
            for block in (getattr(result, "content", None) or [])
            if getattr(block, "text", None)
        ]
        raise MCPCallError("MCP tool сообщил ошибку: " + ("\n".join(messages) or "без подробностей"))
    structured = getattr(result, "structured_content", None)
    if structured is None:
        structured = getattr(result, "structuredContent", None)
    if structured is not None:
        if hasattr(structured, "model_dump"):
            return structured.model_dump(by_alias=True, mode="json", exclude_none=True)
        return structured
    blocks = getattr(result, "content", None) or []
    texts = [block.text for block in blocks if getattr(block, "text", None)]
    if not texts:
        return {"content": []}
    joined = "\n".join(texts).strip()
    try:
        return json.loads(joined)
    except json.JSONDecodeError:
        return {"text": joined}


def _cache_key(url: str, tool_name: str, arguments: dict[str, Any]) -> str:
    canonical = json.dumps(arguments, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return f"{url}\n{tool_name}\n{canonical}"


def get_cached_external(key: str) -> Any | None:
    now = time.monotonic()
    with _EXTERNAL_CACHE_LOCK:
        cached = _EXTERNAL_CACHE.get(key)
        if cached is None:
            return None
        expires_at, value = cached
        if expires_at <= now:
            _EXTERNAL_CACHE.pop(key, None)
            return None
        _EXTERNAL_CACHE.move_to_end(key)
        return copy.deepcopy(value)


def put_cached_external(key: str, value: Any, ttl_seconds: int = EXTERNAL_CACHE_TTL_SECONDS) -> bool:
    """Cache a bounded public result; return False when it is too large or not JSON-safe."""
    try:
        encoded = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return False
    if len(encoded) > EXTERNAL_CACHE_MAX_VALUE_CHARS:
        return False
    with _EXTERNAL_CACHE_LOCK:
        _EXTERNAL_CACHE[key] = (time.monotonic() + ttl_seconds, copy.deepcopy(value))
        _EXTERNAL_CACHE.move_to_end(key)
        while len(_EXTERNAL_CACHE) > EXTERNAL_CACHE_MAX_ENTRIES:
            _EXTERNAL_CACHE.popitem(last=False)
    return True


def clear_external_cache() -> None:
    with _EXTERNAL_CACHE_LOCK:
        _EXTERNAL_CACHE.clear()


async def _run_protocol_operation(
    source: Literal["stdio", "sse", "external"],
    operation,
    *,
    timeout_seconds: float = 12.0,
    external_url: str | None = None,
    sse_url: str | None = None,
    retries: int = 2,
) -> tuple[Any, list[dict[str, Any]], bool]:
    attempts = 1 + (max(retries, 0) if source == "sse" else 0)
    last_error: Exception | None = None
    last_trace: list[dict[str, Any]] = []
    for attempt in range(attempts):
        trace = PacketTrace()
        stage = "connect"
        try:
            async with _transport_streams(
                source,
                timeout_seconds=timeout_seconds,
                external_url=external_url,
                sse_url=sse_url,
            ) as (read_stream, write_stream):
                traced_read = _TracingReceiveStream(read_stream, trace)
                traced_write = _TracingSendStream(write_stream, trace)
                async with ClientSession(
                    traced_read,
                    traced_write,
                    read_timeout_seconds=timeout_seconds,
                ) as session:
                    async with asyncio.timeout(timeout_seconds):
                        await session.initialize()
                        stage = "operation"
                        value = await operation(session, trace)
                    return value, trace.as_list(), False
        except asyncio.CancelledError:
            raise
        except MCPCallError as exc:
            exc.trace = trace.as_list()
            raise
        except Exception as exc:
            last_error = exc
            last_trace = trace.as_list()
            # Retry only connection/handshake failures on local SSE. Once the
            # operation starts, never replay a possible tools/call request.
            if source != "sse" or stage == "operation" or attempt + 1 >= attempts:
                break
            await asyncio.sleep(0.2 * (2**attempt))
    if isinstance(last_error, TimeoutError):
        raise MCPCallError(f"MCP-запрос превысил таймаут {timeout_seconds:g} с.", last_trace) from last_error
    if last_error is None:
        raise MCPCallError("Не удалось выполнить MCP-запрос.", last_trace)
    raise MCPCallError(
        f"Не удалось подключиться к MCP ({source}): {type(last_error).__name__}: {last_error}",
        last_trace,
    ) from last_error


async def discover_tools_async(
    source: Literal["stdio", "sse", "external"],
    *,
    timeout_seconds: float = 10.0,
    external_url: str | None = None,
    sse_url: str | None = None,
    retries: int = 2,
) -> dict[str, Any]:
    async def operation(session: ClientSession, _trace: PacketTrace) -> dict[str, Any]:
        listed = await session.list_tools()
        tools = [_tool_to_dict(tool) for tool in listed.tools]
        if source == "external":
            read_only_pubmed = {
                tool.get("name")
                for tool in tools
                if isinstance(tool.get("name"), str)
                and tool["name"].startswith("pubmed_")
                and (tool.get("annotations") or {}).get("readOnlyHint") is True
            }
            with _DYNAMIC_EXTERNAL_TOOLS_LOCK:
                _DYNAMIC_EXTERNAL_TOOLS.update(read_only_pubmed - EXTERNAL_ALLOWED_TOOLS)
        catalog = None
        if source in {"stdio", "sse"} and any(tool.get("name") == "list_calculators" for tool in tools):
            catalog = payload_from_result(await session.call_tool("list_calculators", {}))
        return {"tools": tools, "catalog": catalog}

    value, packets, _cache_hit = await _run_protocol_operation(
        source,
        operation,
        timeout_seconds=timeout_seconds,
        external_url=external_url,
        sse_url=sse_url,
        retries=retries,
    )
    value["trace"] = packets
    return value


async def call_tool_async(
    source: Literal["stdio", "sse", "external"],
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    *,
    timeout_seconds: float = 12.0,
    external_url: str | None = None,
    sse_url: str | None = None,
    retries: int = 2,
) -> dict[str, Any]:
    arguments = arguments or {}
    with _DYNAMIC_EXTERNAL_TOOLS_LOCK:
        dynamically_allowed = tool_name in _DYNAMIC_EXTERNAL_TOOLS
    if source == "external" and tool_name not in EXTERNAL_ALLOWED_TOOLS and not dynamically_allowed:
        raise MCPCallError("Этот инструмент не входит в разрешённый список PubMed MCP.")
    url = external_url or os.environ.get("PUBMED_MCP_URL", DEFAULT_EXTERNAL_MCP_URL)
    cache_enabled = source == "external" and tool_name in EXTERNAL_CACHEABLE_TOOLS
    key = _cache_key(url, tool_name, arguments) if cache_enabled else ""
    if cache_enabled:
        cached = get_cached_external(key)
        if cached is not None:
            return {"result": cached, "trace": [], "cache_hit": True, "cache_ttl_seconds": EXTERNAL_CACHE_TTL_SECONDS}

    async def operation(session: ClientSession, _trace: PacketTrace) -> Any:
        listed = await session.list_tools()
        known_tools = {tool.name: tool for tool in listed.tools}
        if tool_name not in known_tools:
            raise MCPCallError(f"Инструмент «{tool_name}» не найден на источнике «{source}».")
        if source == "external" and tool_name not in EXTERNAL_ALLOWED_TOOLS:
            discovered = _tool_to_dict(known_tools[tool_name])
            annotations = discovered.get("annotations") or {}
            if not tool_name.startswith("pubmed_") or annotations.get("readOnlyHint") is not True:
                raise MCPCallError("Дополнительный инструмент PubMed не помечен сервером как безопасный, только для чтения.")
        result = await session.call_tool(tool_name, arguments)
        return payload_from_result(result)

    result, packets, _cache_hit = await _run_protocol_operation(
        source,
        operation,
        timeout_seconds=timeout_seconds,
        external_url=external_url,
        sse_url=sse_url,
        retries=retries,
    )
    if source == "external":
        result_size = len(json.dumps(result, ensure_ascii=False, default=str))
        if result_size > EXTERNAL_MAX_RESULT_CHARS:
            raise MCPCallError(
                "Ответ PubMed слишком большой для показа (лимит 2 МБ). Уменьшите выдачу и повторите запрос.",
                packets,
            )
    cache_stored = put_cached_external(key, result) if cache_enabled else False
    return {
        "result": result,
        "trace": packets,
        "cache_hit": False,
        "cache_ttl_seconds": EXTERNAL_CACHE_TTL_SECONDS if cache_stored else None,
        "cache_stored": cache_stored,
    }


def _schema_types(schema: dict[str, Any]) -> list[str]:
    value = schema.get("type", "string")
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [item for item in value if item != "null"]
    return ["string"]


def _coerce_value(name: str, value: Any, schema: dict[str, Any]) -> Any:
    if value is None or value == "":
        return None
    variants = schema.get("anyOf") or schema.get("oneOf")
    if isinstance(variants, list):
        for variant in variants:
            if not isinstance(variant, dict):
                continue
            variant_types = _schema_types(variant)
            if isinstance(value, list) != ("array" in variant_types):
                continue
            try:
                return _coerce_value(name, value, variant)
            except ValueError:
                continue
        raise ValueError(f"Поле «{name}» не соответствует ни одному из допустимых вариантов.")
    enum = schema.get("enum")
    types = _schema_types(schema)
    target = types[0] if types else "string"
    try:
        if target == "integer":
            if isinstance(value, bool):
                raise ValueError
            if isinstance(value, float) and not value.is_integer():
                raise ValueError
            converted = int(value)
        elif target == "number":
            if isinstance(value, bool):
                raise ValueError
            converted = float(value)
            if not math.isfinite(converted):
                raise ValueError
        elif target == "boolean":
            if isinstance(value, bool):
                converted = value
            elif isinstance(value, str) and value.lower() in {"true", "false"}:
                converted = value.lower() == "true"
            else:
                raise ValueError
        elif target == "array":
            if isinstance(value, str):
                text = value.strip()
                converted = json.loads(text) if text.startswith("[") else [part.strip() for part in text.split(",") if part.strip()]
            else:
                converted = value
            if not isinstance(converted, list):
                raise ValueError
        elif target == "object":
            converted = json.loads(value) if isinstance(value, str) else value
            if not isinstance(converted, dict):
                raise ValueError
        else:
            converted = str(value).strip()
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError(f"Поле «{name}» не соответствует типу {target}.") from exc
    if enum is not None and converted not in enum:
        raise ValueError(f"Поле «{name}» должно быть одним из: {', '.join(map(str, enum))}.")
    if isinstance(converted, int | float) and not isinstance(converted, bool):
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        exclusive_minimum = schema.get("exclusiveMinimum")
        exclusive_maximum = schema.get("exclusiveMaximum")
        if minimum is not None and converted < minimum:
            raise ValueError(f"Поле «{name}» меньше допустимого минимума {minimum}.")
        if exclusive_minimum is not None and converted <= exclusive_minimum:
            raise ValueError(f"Поле «{name}» должно быть больше допустимого минимума {exclusive_minimum}.")
        if maximum is not None and converted > maximum:
            raise ValueError(f"Поле «{name}» больше допустимого максимума {maximum}.")
        if exclusive_maximum is not None and converted >= exclusive_maximum:
            raise ValueError(f"Поле «{name}» должно быть меньше допустимого максимума {exclusive_maximum}.")
    return converted


def sanitize_arguments(input_schema: dict[str, Any], raw_values: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Coerce safe UI strings to schema types and apply declared non-clinical defaults.

    This function never invents or clamps required clinical measurements. Missing
    required fields are reported to the caller instead.
    """
    properties = input_schema.get("properties") or {}
    required = set(input_schema.get("required") or [])
    cleaned: dict[str, Any] = {}
    defaults_applied: list[str] = []
    for name, prop in properties.items():
        if not isinstance(prop, dict):
            continue
        if name not in raw_values or raw_values[name] is None or raw_values[name] == "":
            if "default" in prop:
                cleaned[name] = _coerce_value(name, prop["default"], prop)
                defaults_applied.append(name)
            elif name in required:
                raise ValueError(f"Заполните обязательное поле «{name}».")
            continue
        cleaned[name] = _coerce_value(name, raw_values[name], prop)
    unknown = set(raw_values) - set(properties)
    if unknown:
        raise ValueError("Неизвестные поля: " + ", ".join(sorted(unknown)))
    return cleaned, defaults_applied


def run_async(coro):
    return asyncio.run(coro)


def discover_tools_sync(source: Literal["stdio", "sse", "external"], **kwargs) -> dict[str, Any]:
    return run_async(discover_tools_async(source, **kwargs))


def call_tool_sync(source: Literal["stdio", "sse", "external"], tool_name: str, arguments: dict[str, Any] | None = None, **kwargs) -> dict[str, Any]:
    return run_async(call_tool_async(source, tool_name, arguments, **kwargs))
