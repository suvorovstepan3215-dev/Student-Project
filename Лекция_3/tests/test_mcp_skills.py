"""Скиллы на MCP-поверхности: каталог, инструкции, запуск, границы входа.

Проверяется главное требование: MCP-host может пользоваться теми же скиллами,
что и интерфейс врача, но не получает ни путей файловой системы, ни ключей, а
неизвестное имя не превращается в чтение произвольного файла.
"""

import asyncio
import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import mcp_client  # noqa: E402
import mcp_server  # noqa: E402
import mcp_service  # noqa: E402

SKILL_TOOLS = {"list_skills", "read_skill", "run_skill"}


# ------------------------------------------------------------------ схема
def test_skill_tools_are_registered_with_bounded_inputs():
    tools = {tool.name: tool for tool in asyncio.run(mcp_server.mcp.list_tools())}
    assert SKILL_TOOLS <= set(tools)
    read_schema = tools["read_skill"].input_schema["properties"]["name"]
    run_schema = tools["run_skill"].input_schema["properties"]["name"]
    assert read_schema["maxLength"] == 64 and "minLength" in read_schema
    assert run_schema["maxLength"] == 64
    # Все три скилл-инструмента только читают и не ходят в интернет.
    for name in SKILL_TOOLS:
        annotations = tools[name].annotations
        assert annotations.read_only_hint is True
        assert annotations.open_world_hint is False


# ---------------------------------------------------------------- сервис
def test_catalog_exposes_no_local_paths_or_script_names():
    catalog = mcp_service.list_skills_catalog()
    assert {item["name"] for item in catalog["skills"]} == {
        "citation-audit",
        "evidence-check",
        "package-check",
        "query-builder",
        "retrieval-eval",
    }
    for item in catalog["skills"]:
        assert set(item) == {"name", "description"}
        assert "/" not in item["name"]
    # Измерение маршрутизации отдаётся вместе с каталогом, а не отдельным отчётом.
    assert catalog["trigger_check"]["accuracy"] == 1.0
    collisions = catalog["trigger_check"]["collisions"]
    assert [item for item in collisions if not item.get("resolved")] == []
    assert [item for item in collisions if not item.get("resolved_ok")] == []


def test_full_instructions_are_returned_only_for_a_known_skill():
    answer = mcp_service.read_skill_text("query-builder")
    assert "## Когда срабатывает" in answer["instructions"]
    assert "query-builder" in answer["available"]
    with pytest.raises(ValueError) as error:
        mcp_service.read_skill_text("../../etc/passwd")
    assert "Некорректное имя" in str(error.value)


def test_running_a_skill_returns_a_verdict_not_a_traceback():
    answer = mcp_service.run_skill_tool(
        "evidence-check", {"answer": "Факт [1].", "fragments": [{"n": 1, "status": "active"}]}
    )
    assert answer["status"] == "ok"
    assert answer["result"]["verdict"] == "pass"
    assert answer["duration_ms"] is not None
    assert answer["not_clinical_advice"] is True


def test_a_failing_skill_is_reported_as_a_result():
    answer = mcp_service.run_skill_tool("citation-audit", {"answer": "", "fragments": []})
    assert answer["status"] in {"ok", "error"}
    assert answer["result"].get("error")


def test_payload_is_bounded_and_typed():
    with pytest.raises(ValueError):
        mcp_service.run_skill_tool("evidence-check", "not a dict")
    with pytest.raises(ValueError) as error:
        mcp_service.run_skill_tool("evidence-check", {"answer": "я" * 30_000})
    assert "длиннее" in str(error.value)


def test_unknown_skill_name_is_a_clear_error():
    with pytest.raises(ValueError) as error:
        mcp_service.run_skill_tool("nope", {})
    assert "Скилл не найден" in str(error.value)


# ------------------------------------------------------------ реальный stdio
def test_stdio_host_can_list_and_run_skills(monkeypatch, tmp_path):
    """Тот же путь, которым пойдёт внешний агент: поднять сервер и вызвать tool."""
    monkeypatch.setenv("TRACKER_DATA_DIR", str(tmp_path))

    async def exercise():
        catalog = await asyncio.wait_for(mcp_client.call_tool("list_skills", {}), timeout=60)
        builder = await asyncio.wait_for(
            mcp_client.call_tool(
                "run_skill",
                {"name": "query-builder", "payload": {"question": "метформин при диабете 2 типа"}},
            ),
            timeout=60,
        )
        instructions = await asyncio.wait_for(
            mcp_client.call_tool("read_skill", {"name": "retrieval-eval"}), timeout=60
        )
        return catalog, builder, instructions

    catalog, builder, instructions = asyncio.run(exercise())
    assert len(catalog["skills"]) == 5
    assert builder["status"] == "ok"
    assert "metformin" in builder["result"]["terms"]
    assert "recall" in instructions["instructions"]
    # MCP-поверхность по-прежнему ничего не пишет в историю.
    assert not (tmp_path / "history.json").exists()
